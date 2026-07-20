from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from lingomux.errors import InvalidInputError, ProviderResponseError
from lingomux.languages import languages_match, normalize_language_tag, normalize_translation_target
from lingomux.subtitles import Severity, SubtitleCue, TimedDocument, lint_document
from lingomux.translation.contracts import (
    ImmutableStringDictionary,
    TranslationBatch,
    TranslationProvider,
    TranslationResult,
    TranslationText,
)

DEFAULT_MAX_BATCH_CHARACTERS = 12_000
DEFAULT_MAX_BATCH_BYTES = 48_000


class TranslationSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_language: str
    target_language: str
    dialogue_register: str = "natural dialogue"
    glossary: ImmutableStringDictionary = Field(default_factory=dict, validate_default=True)
    max_batch_cues: int = Field(default=16, ge=1, le=100)
    max_batch_characters: int = Field(default=DEFAULT_MAX_BATCH_CHARACTERS, ge=1)
    max_batch_bytes: int = Field(default=DEFAULT_MAX_BATCH_BYTES, ge=1)
    context_cues: int = Field(default=3, ge=0, le=20)
    scene_gap_us: int = Field(default=8_000_000, ge=0)

    @field_serializer("glossary")
    def serialize_glossary(self, value: Mapping[str, str]) -> dict[str, str]:
        return dict(value)


def translate_document(
    document: TimedDocument,
    provider: TranslationProvider,
    settings: TranslationSettings,
) -> TimedDocument:
    source_language = normalize_language_tag(settings.source_language)
    target_language = normalize_translation_target(settings.target_language)
    document_language = normalize_language_tag(document.language)
    if source_language == target_language:
        raise InvalidInputError("Source and target languages must differ")
    if document_language != "und" and not languages_match(document_language, source_language):
        raise InvalidInputError(
            f"Source subtitle language {document_language} does not match {source_language}"
        )
    source_lint = lint_document(document)
    timing_errors = [
        issue
        for issue in source_lint.issues
        if issue.severity is Severity.ERROR
        and issue.code in {"cue-order", "cue-overlap", "empty-document"}
    ]
    if timing_errors:
        codes = ", ".join(sorted({issue.code for issue in timing_errors}))
        raise InvalidInputError(f"Source subtitle has blocking timing errors: {codes}")
    batches = build_batches(
        document,
        source_language=source_language,
        target_language=target_language,
        dialogue_register=settings.dialogue_register,
        glossary=settings.glossary,
        max_batch_cues=settings.max_batch_cues,
        max_batch_characters=settings.max_batch_characters,
        max_batch_bytes=settings.max_batch_bytes,
        context_cues=settings.context_cues,
        scene_gap_us=settings.scene_gap_us,
    )
    translated: dict[str, str] = {}
    for batch in batches:
        result = _translate_with_fallback(provider, batch)
        translated.update({item.cue_id: item.text for item in result.translations})

    missing = [cue.id for cue in document.cues if cue.id not in translated]
    if missing:
        raise ProviderResponseError(f"Provider omitted cue IDs: {', '.join(missing)}")
    return TimedDocument(
        language=target_language,
        cues=[
            SubtitleCue(
                id=cue.id,
                start_us=cue.start_us,
                end_us=cue.end_us,
                text=translated[cue.id],
            )
            for cue in document.cues
        ],
    )


def build_batches(
    document: TimedDocument,
    *,
    source_language: str,
    target_language: str,
    dialogue_register: str,
    glossary: Mapping[str, str],
    max_batch_cues: int,
    max_batch_characters: int = DEFAULT_MAX_BATCH_CHARACTERS,
    max_batch_bytes: int = DEFAULT_MAX_BATCH_BYTES,
    context_cues: int,
    scene_gap_us: int,
) -> list[TranslationBatch]:
    scenes = _split_scenes(document.cues, scene_gap_us)
    batches: list[TranslationBatch] = []
    for scene in scenes:
        for start, end in _batch_ranges(
            scene,
            max_batch_cues,
            max_batch_characters,
            max_batch_bytes,
        ):
            batches.append(
                TranslationBatch(
                    source_language=source_language,
                    target_language=target_language,
                    dialogue_register=dialogue_register,
                    glossary=glossary,
                    context_before=[
                        _translation_text(cue)
                        for cue in scene[max(0, start - context_cues) : start]
                    ],
                    cues=[_translation_text(cue) for cue in scene[start:end]],
                    context_after=[
                        _translation_text(cue)
                        for cue in scene[end : min(len(scene), end + context_cues)]
                    ],
                )
            )
    return batches


def _batch_ranges(
    scene: list[SubtitleCue],
    max_batch_cues: int,
    max_batch_characters: int,
    max_batch_bytes: int,
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start = 0
    while start < len(scene):
        end = start
        character_count = 0
        byte_count = 0
        while end < len(scene) and end - start < max_batch_cues:
            cue = scene[end]
            cue_characters = len(cue.text)
            cue_bytes = len(cue.text.encode("utf-8"))
            if cue_characters > max_batch_characters:
                raise InvalidInputError(
                    f"Cue {cue.id} has {cue_characters} characters, above the "
                    f"batch limit of {max_batch_characters}"
                )
            if cue_bytes > max_batch_bytes:
                raise InvalidInputError(
                    f"Cue {cue.id} has {cue_bytes} UTF-8 bytes, above the "
                    f"batch limit of {max_batch_bytes}"
                )
            if end > start and (
                character_count + cue_characters > max_batch_characters
                or byte_count + cue_bytes > max_batch_bytes
            ):
                break
            character_count += cue_characters
            byte_count += cue_bytes
            end += 1
        ranges.append((start, end))
        start = end
    return ranges


def _translate_with_fallback(
    provider: TranslationProvider,
    batch: TranslationBatch,
) -> TranslationResult:
    try:
        result = provider.translate(batch)
        _validate_result(batch, result)
        return result
    except ProviderResponseError:
        if len(batch.cues) == 1:
            raise
        midpoint = len(batch.cues) // 2
        left = batch.model_copy(
            update={
                "cues": batch.cues[:midpoint],
            }
        )
        right = batch.model_copy(
            update={
                "cues": batch.cues[midpoint:],
            }
        )
        left_result = _translate_with_fallback(provider, left)
        right_result = _translate_with_fallback(provider, right)
        return TranslationResult(
            translations=tuple(left_result.translations) + tuple(right_result.translations)
        )


def _validate_result(batch: TranslationBatch, result: TranslationResult) -> None:
    expected = [cue.cue_id for cue in batch.cues]
    received = [cue.cue_id for cue in result.translations]
    if len(received) != len(set(received)):
        raise ProviderResponseError("Provider returned duplicate cue IDs")
    if set(received) != set(expected):
        raise ProviderResponseError("Provider returned missing or unexpected cue IDs")
    if any(not cue.text.strip() for cue in result.translations):
        raise ProviderResponseError("Provider returned an empty translation")


def _split_scenes(cues: Sequence[SubtitleCue], scene_gap_us: int) -> list[list[SubtitleCue]]:
    scenes: list[list[SubtitleCue]] = []
    current: list[SubtitleCue] = []
    previous: SubtitleCue | None = None
    for cue in cues:
        if previous is not None and cue.start_us - previous.end_us > scene_gap_us:
            scenes.append(current)
            current = []
        current.append(cue)
        previous = cue
    if current:
        scenes.append(current)
    return scenes


def _translation_text(cue: SubtitleCue) -> TranslationText:
    return TranslationText(cue_id=cue.id, text=cue.text)
