import pytest

from lingomux.errors import InvalidInputError, ProviderResponseError
from lingomux.subtitles import SubtitleCue, TimedDocument
from lingomux.translation import (
    TranslationBatch,
    TranslationResult,
    TranslationSettings,
    TranslationText,
    translate_document,
)
from lingomux.translation.service import build_batches


class EchoProvider:
    name = "echo"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        return TranslationResult(
            translations=[
                TranslationText(cue_id=cue.cue_id, text=f"fa:{cue.text}") for cue in batch.cues
            ]
        )


class SplitFallbackProvider:
    name = "split"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        if len(batch.cues) > 1:
            raise ProviderResponseError("batch rejected")
        cue = batch.cues[0]
        return TranslationResult(
            translations=[TranslationText(cue_id=cue.cue_id, text=f"fa:{cue.text}")]
        )


class MeasuredSplitProvider:
    name = "measured-split"

    def __init__(self) -> None:
        self.request_text_counts: list[int] = []

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        self.request_text_counts.append(
            len(batch.context_before) + len(batch.cues) + len(batch.context_after)
        )
        if len(batch.cues) > 1:
            raise ProviderResponseError("batch rejected")
        cue = batch.cues[0]
        return TranslationResult(
            translations=[TranslationText(cue_id=cue.cue_id, text=f"fa:{cue.text}")]
        )


class CountingProvider(EchoProvider):
    def __init__(self) -> None:
        self.call_count = 0

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        self.call_count += 1
        return super().translate(batch)


def sample_document() -> TimedDocument:
    return TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="One"),
            SubtitleCue(id="2", start_us=1_100_000, end_us=2_000_000, text="Two"),
            SubtitleCue(id="3", start_us=12_000_000, end_us=13_000_000, text="Three"),
        ],
    )


def test_batches_stop_at_scene_boundaries() -> None:
    batches = build_batches(
        sample_document(),
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={},
        max_batch_cues=1,
        context_cues=1,
        scene_gap_us=8_000_000,
    )

    assert len(batches) == 3
    assert [item.cue_id for item in batches[0].context_after] == ["2"]
    assert batches[2].context_before == []


def test_translation_preserves_ids_and_timing() -> None:
    translated = translate_document(
        sample_document(),
        EchoProvider(),
        TranslationSettings(source_language="en", target_language="fa", max_batch_cues=2),
    )

    assert translated.language == "fa"
    assert [cue.id for cue in translated.cues] == ["1", "2", "3"]
    assert translated.cues[1].start_us == 1_100_000
    assert translated.cues[1].text == "fa:Two"


def test_malformed_batch_falls_back_to_single_cues() -> None:
    translated = translate_document(
        sample_document(),
        SplitFallbackProvider(),
        TranslationSettings(source_language="en", target_language="fa", max_batch_cues=3),
    )

    assert [cue.text for cue in translated.cues] == ["fa:One", "fa:Two", "fa:Three"]


def test_fallback_requests_shrink_with_each_split() -> None:
    provider = MeasuredSplitProvider()

    translate_document(
        sample_document(),
        provider,
        TranslationSettings(
            source_language="en",
            target_language="fa",
            max_batch_cues=3,
            context_cues=0,
            scene_gap_us=20_000_000,
        ),
    )

    assert provider.request_text_counts == [3, 1, 2, 1, 1]


def test_translation_rejects_source_timing_errors_before_provider_call() -> None:
    provider = CountingProvider()
    source = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=2_000_000, text="First cue"),
            SubtitleCue(id="2", start_us=1_000_000, end_us=3_000_000, text="Second cue"),
        ],
    )

    with pytest.raises(InvalidInputError, match="cue-overlap"):
        translate_document(
            source,
            provider,
            TranslationSettings(source_language="en", target_language="fa"),
        )

    assert provider.call_count == 0


def test_translation_rejects_empty_source_before_provider_call() -> None:
    provider = CountingProvider()

    with pytest.raises(InvalidInputError, match="empty-document"):
        translate_document(
            TimedDocument(language="en"),
            provider,
            TranslationSettings(source_language="en", target_language="fa"),
        )

    assert provider.call_count == 0


def test_translation_rejects_out_of_order_source_before_provider_call() -> None:
    provider = CountingProvider()
    source = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=2_000_000, end_us=3_000_000, text="Later cue"),
            SubtitleCue(id="2", start_us=1_000_000, end_us=1_500_000, text="Earlier cue"),
        ],
    )

    with pytest.raises(InvalidInputError, match="cue-order"):
        translate_document(
            source,
            provider,
            TranslationSettings(source_language="en", target_language="fa"),
        )

    assert provider.call_count == 0


def test_translation_rejects_mislabeled_source_before_provider_call() -> None:
    provider = CountingProvider()
    source = sample_document().model_copy(update={"language": "fr"})

    with pytest.raises(InvalidInputError, match="does not match en"):
        translate_document(
            source,
            provider,
            TranslationSettings(source_language="en", target_language="fa"),
        )

    assert provider.call_count == 0


def test_translation_rejects_exact_same_language_before_provider_call() -> None:
    provider = CountingProvider()

    with pytest.raises(InvalidInputError, match="must differ"):
        translate_document(
            sample_document(),
            provider,
            TranslationSettings(source_language="en", target_language="en"),
        )

    assert provider.call_count == 0


def test_translation_allows_undetermined_document_language() -> None:
    provider = CountingProvider()
    source = sample_document().model_copy(update={"language": "und"})

    translated = translate_document(
        source,
        provider,
        TranslationSettings(source_language="en", target_language="fa"),
    )

    assert translated.language == "fa"
    assert provider.call_count > 0


def test_translation_allows_regional_localization() -> None:
    provider = CountingProvider()
    source = sample_document().model_copy(update={"language": "en-GB"})

    translated = translate_document(
        source,
        provider,
        TranslationSettings(source_language="en-GB", target_language="en-US"),
    )

    assert translated.language == "en-US"
    assert provider.call_count > 0
