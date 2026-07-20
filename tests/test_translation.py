from lingomux.errors import ProviderResponseError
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
