import json
from typing import cast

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


class GlossarySplitProvider:
    name = "glossary-split"

    def __init__(self) -> None:
        self.glossaries: list[dict[str, str]] = []

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        self.glossaries.append(dict(batch.glossary))
        if len(batch.cues) > 1:
            raise ProviderResponseError("batch rejected")
        return TranslationResult(
            translations=[TranslationText(cue_id=batch.cues[0].cue_id, text="translated")]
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
    assert batches[2].context_before == ()


def test_batches_obey_character_limit() -> None:
    batches = build_batches(
        sample_document(),
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={},
        max_batch_cues=16,
        max_batch_characters=6,
        context_cues=0,
        scene_gap_us=8_000_000,
    )

    assert [[item.cue_id for item in batch.cues] for batch in batches] == [
        ["1", "2"],
        ["3"],
    ]


def test_batches_reject_one_oversized_cue() -> None:
    with pytest.raises(InvalidInputError, match=r"Cue 1 has 3 characters.*limit of 2"):
        build_batches(
            sample_document(),
            source_language="en",
            target_language="fa",
            dialogue_register="natural dialogue",
            glossary={},
            max_batch_cues=16,
            max_batch_characters=2,
            context_cues=0,
            scene_gap_us=8_000_000,
        )


def test_batches_obey_utf8_byte_limit() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="é"),
            SubtitleCue(id="2", start_us=1_100_000, end_us=2_000_000, text="é"),
        ],
    )

    batches = build_batches(
        document,
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={},
        max_batch_cues=16,
        max_batch_characters=10,
        max_batch_bytes=2,
        context_cues=0,
        scene_gap_us=8_000_000,
    )

    assert [[item.cue_id for item in batch.cues] for batch in batches] == [["1"], ["2"]]


def test_batches_reject_one_oversized_utf8_cue() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="é")],
    )

    with pytest.raises(InvalidInputError, match=r"Cue 1 has 2 UTF-8 bytes.*limit of 1"):
        build_batches(
            document,
            source_language="en",
            target_language="fa",
            dialogue_register="natural dialogue",
            glossary={},
            max_batch_cues=16,
            max_batch_characters=10,
            max_batch_bytes=1,
            context_cues=0,
            scene_gap_us=8_000_000,
        )


def test_batch_glossary_keeps_related_terms_in_source_order() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=1_000_000,
                text="Captain, meet me at Central Station.",
            )
        ],
    )

    batch = build_batches(
        document,
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={
            "Harbor": "bandar",
            "Captain": "kapitan",
            "Central Station": "istgah markazi",
        },
        max_batch_cues=16,
        context_cues=0,
        scene_gap_us=8_000_000,
    )[0]

    assert list(batch.glossary) == ["Captain", "Central Station"]
    assert dict(batch.glossary) == {
        "Captain": "kapitan",
        "Central Station": "istgah markazi",
    }
    assert not isinstance(batch.glossary, dict)


def test_batch_glossary_omits_unrelated_terms() -> None:
    batch = build_batches(
        sample_document(),
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={"Captain": "kapitan", "Station": "istgah"},
        max_batch_cues=16,
        context_cues=0,
        scene_gap_us=20_000_000,
    )[0]

    assert dict(batch.glossary) == {}


def test_batch_glossary_matches_unicode_case_variants() -> None:
    document = TimedDocument(
        language="de",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=1_000_000,
                text="DIE STRASSE IST GESPERRT.",
            )
        ],
    )

    batch = build_batches(
        document,
        source_language="de",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={"Stra\u00dfe": "khiyaban"},
        max_batch_cues=16,
        context_cues=0,
        scene_gap_us=8_000_000,
    )[0]

    assert dict(batch.glossary) == {"Stra\u00dfe": "khiyaban"}


def test_batch_glossary_rejects_substring_matches() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=1_000_000,
                text="The captaincy changed after concatenation.",
            )
        ],
    )

    batch = build_batches(
        document,
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={"Captain": "kapitan", "cat": "gorbe"},
        max_batch_cues=16,
        context_cues=0,
        scene_gap_us=8_000_000,
    )[0]

    assert dict(batch.glossary) == {}


def test_batch_glossary_includes_context_only_matches() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=1_000_000,
                text="The Captain is waiting.",
            ),
            SubtitleCue(
                id="2",
                start_us=1_100_000,
                end_us=2_000_000,
                text="Leave now.",
            ),
        ],
    )

    second_batch = build_batches(
        document,
        source_language="en",
        target_language="fa",
        dialogue_register="natural dialogue",
        glossary={"Captain": "kapitan"},
        max_batch_cues=1,
        context_cues=1,
        scene_gap_us=8_000_000,
    )[1]

    assert "Captain" not in second_batch.cues[0].text
    assert dict(second_batch.glossary) == {"Captain": "kapitan"}


def test_split_batches_recalculate_relevant_glossary() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=1_000_000,
                text="Captain arrived.",
            ),
            SubtitleCue(
                id="2",
                start_us=1_100_000,
                end_us=2_000_000,
                text="Station closed.",
            ),
        ],
    )
    provider = GlossarySplitProvider()

    translate_document(
        document,
        provider,
        TranslationSettings(
            source_language="en",
            target_language="fa",
            glossary={"Captain": "kapitan", "Station": "istgah"},
            max_batch_cues=2,
            context_cues=0,
        ),
    )

    assert provider.glossaries == [
        {"Captain": "kapitan", "Station": "istgah"},
        {"Captain": "kapitan"},
        {"Station": "istgah"},
    ]


def test_translation_contracts_copy_and_freeze_collections() -> None:
    glossary = {"Captain": "kapitan"}
    cue_list = [TranslationText(cue_id="1", text="Translate me")]
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        glossary=glossary,
        cues=cue_list,
    )
    result = TranslationResult(translations=cue_list)
    settings = TranslationSettings(
        source_language="en",
        target_language="fa",
        glossary=glossary,
    )
    glossary["Captain"] = "changed"
    cue_list.append(TranslationText(cue_id="2", text="Later"))

    assert batch.glossary == {"Captain": "kapitan"}
    assert settings.glossary == {"Captain": "kapitan"}
    assert len(batch.cues) == 1
    assert len(result.translations) == 1

    mutable_batch_glossary = cast(dict[str, str], batch.glossary)
    mutable_settings_glossary = cast(dict[str, str], settings.glossary)
    with pytest.raises(TypeError):
        mutable_batch_glossary["Station"] = "istgah"
    with pytest.raises(AttributeError):
        mutable_batch_glossary.update({"Station": "istgah"})
    with pytest.raises(AttributeError):
        mutable_settings_glossary.pop("Captain")
    assert not isinstance(batch.glossary, dict)
    with pytest.raises(AttributeError):
        cast(list[TranslationText], batch.cues).append(TranslationText(cue_id="2", text="Later"))
    with pytest.raises(AttributeError):
        cast(list[TranslationText], result.translations).clear()


def test_translation_models_keep_json_collection_shapes() -> None:
    cue = TranslationText(cue_id="1", text="Translate me")
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        glossary={"Captain": "kapitan"},
        context_before=[TranslationText(cue_id="0", text="Earlier")],
        cues=[cue],
        context_after=[TranslationText(cue_id="2", text="Later")],
    )
    result = TranslationResult(translations=[cue])
    settings = TranslationSettings(
        source_language="en",
        target_language="fa",
        glossary={"Captain": "kapitan"},
    )

    batch_json = json.loads(batch.model_dump_json())
    result_json = json.loads(result.model_dump_json())
    settings_json = json.loads(settings.model_dump_json())

    assert isinstance(batch_json["glossary"], dict)
    assert isinstance(batch_json["context_before"], list)
    assert isinstance(batch_json["cues"], list)
    assert isinstance(batch_json["context_after"], list)
    assert isinstance(result_json["translations"], list)
    assert settings_json["glossary"] == {"Captain": "kapitan"}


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
