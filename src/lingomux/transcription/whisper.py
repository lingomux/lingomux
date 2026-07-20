from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from lingomux.errors import TranscriptionError
from lingomux.languages import normalize_language_tag
from lingomux.subtitles import SubtitleCue, TimedDocument

MAXIMUM_WHISPER_JSON_BYTES = 50_000_000


class WhisperSegment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_interval(self) -> WhisperSegment:
        if self.end <= self.start:
            raise ValueError("segment end must be after its start")
        return self


class WhisperPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language: str | None = None
    segments: list[WhisperSegment]


def read_whisper_json(
    path: Path,
    *,
    language: str | None = None,
) -> TimedDocument:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_WHISPER_JSON_BYTES + 1)
        if len(raw_content) > MAXIMUM_WHISPER_JSON_BYTES:
            raise TranscriptionError("Whisper JSON exceeds the 50 MB input limit")
        payload: object = json.loads(raw_content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TranscriptionError(f"Cannot read Whisper JSON: {path}") from error
    return parse_whisper_payload(payload, language=language)


def parse_whisper_payload(
    payload: object,
    *,
    language: str | None = None,
) -> TimedDocument:
    try:
        parsed = WhisperPayload.model_validate(payload)
    except ValidationError as error:
        raise TranscriptionError("Whisper returned an invalid segment document") from error

    document_language = language or parsed.language
    if document_language is None:
        raise TranscriptionError("Whisper output does not identify the spoken language")
    normalized_language = normalize_language_tag(document_language)
    cues: list[SubtitleCue] = []
    try:
        for index, segment in enumerate(parsed.segments, start=1):
            start_us = round(segment.start * 1_000) * 1_000
            end_us = round(segment.end * 1_000) * 1_000
            cues.append(
                SubtitleCue(
                    id=str(index),
                    start_us=start_us,
                    end_us=end_us,
                    text=segment.text.strip(),
                )
            )
        return TimedDocument(language=normalized_language, cues=cues)
    except ValidationError as error:
        raise TranscriptionError(
            "Whisper returned a segment that cannot be written as SRT"
        ) from error
