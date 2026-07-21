from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from lingomux.errors import TranscriptionError
from lingomux.languages import normalize_language_tag
from lingomux.subtitles import SubtitleCue, TimedDocument
from lingomux.transcription.evidence import (
    SegmentEvidence,
    SpeechBackend,
    TranscriptionEvidence,
    WordTiming,
    WordTimingStatus,
)

MAXIMUM_WHISPERX_JSON_BYTES = 100_000_000


class WhisperXWordPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    word: str = Field(min_length=1, max_length=500)
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    score: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    speaker: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_interval(self) -> WhisperXWordPayload:
        if (self.start is None) != (self.end is None):
            raise ValueError("word timing requires both start and end")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("word end must be after its start")
        return self


class WhisperXSegmentPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=20_000)
    words: tuple[WhisperXWordPayload, ...] = ()

    @model_validator(mode="after")
    def validate_interval(self) -> WhisperXSegmentPayload:
        if self.end <= self.start:
            raise ValueError("segment end must be after its start")
        return self


class WhisperXPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str = Field(min_length=1, max_length=500)
    model_revision: str | None = Field(default=None, max_length=500)
    alignment_model: str | None = Field(default=None, max_length=500)
    device: str = Field(min_length=1, max_length=100)
    compute_type: str | None = Field(default=None, max_length=100)
    language: str = Field(min_length=2, max_length=100)
    language_probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    segments: tuple[WhisperXSegmentPayload, ...]


class WhisperXResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    document: TimedDocument
    evidence: TranscriptionEvidence
    alignment_model: str | None


def read_whisperx_json(path: Path) -> WhisperXResult:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_WHISPERX_JSON_BYTES + 1)
        if len(raw_content) > MAXIMUM_WHISPERX_JSON_BYTES:
            raise TranscriptionError("WhisperX JSON exceeds the 100 MB input limit")
        payload: object = json.loads(raw_content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TranscriptionError(f"Cannot read WhisperX JSON: {path}") from error
    return parse_whisperx_payload(payload)


def read_whisperx_cli_json(
    path: Path,
    *,
    model: str,
    model_revision: str | None,
    alignment_model: str | None,
    device: str,
    compute_type: str,
    language: str | None = None,
) -> WhisperXResult:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_WHISPERX_JSON_BYTES + 1)
        if len(raw_content) > MAXIMUM_WHISPERX_JSON_BYTES:
            raise TranscriptionError("WhisperX JSON exceeds the 100 MB input limit")
        decoded: object = json.loads(raw_content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TranscriptionError(f"Cannot read WhisperX JSON: {path}") from error
    if not isinstance(decoded, dict):
        raise TranscriptionError("WhisperX CLI returned a non-object JSON document")
    payload = cast(dict[str, object], decoded).copy()
    payload.update(
        model=model,
        model_revision=model_revision,
        alignment_model=alignment_model,
        device=device,
        compute_type=compute_type,
    )
    if language is not None:
        payload["language"] = language
    return parse_whisperx_payload(payload)


def parse_whisperx_payload(payload: object) -> WhisperXResult:
    try:
        parsed = WhisperXPayload.model_validate(payload)
    except ValidationError as error:
        raise TranscriptionError("WhisperX returned invalid alignment data") from error

    language = normalize_language_tag(parsed.language)
    cues: list[SubtitleCue] = []
    evidence_segments: list[SegmentEvidence] = []
    try:
        for index, segment in enumerate(parsed.segments, start=1):
            cue_id = str(index)
            start_us = _seconds_to_microseconds(segment.start)
            end_us = _seconds_to_microseconds(segment.end)
            text = segment.text.strip()
            words = tuple(_word_evidence(word) for word in segment.words)
            cues.append(SubtitleCue(id=cue_id, start_us=start_us, end_us=end_us, text=text))
            evidence_segments.append(
                SegmentEvidence(
                    cue_id=cue_id,
                    start_us=start_us,
                    end_us=end_us,
                    text=text,
                    words=words,
                )
            )
        document = TimedDocument(language=language, cues=cues)
        evidence = TranscriptionEvidence(
            backend=SpeechBackend.WHISPERX,
            model=parsed.model,
            model_revision=parsed.model_revision,
            device=parsed.device,
            compute_type=parsed.compute_type,
            language=language,
            language_probability=parsed.language_probability,
            segments=tuple(evidence_segments),
        )
    except ValidationError as error:
        raise TranscriptionError("WhisperX returned unusable cue timing") from error
    return WhisperXResult(
        document=document,
        evidence=evidence,
        alignment_model=parsed.alignment_model,
    )


def _word_evidence(word: WhisperXWordPayload) -> WordTiming:
    status = WordTimingStatus.ALIGNED if word.start is not None else WordTimingStatus.UNKNOWN
    return WordTiming(
        text=word.word,
        start_us=_seconds_to_microseconds(word.start) if word.start is not None else None,
        end_us=_seconds_to_microseconds(word.end) if word.end is not None else None,
        confidence=word.score,
        status=status,
        speaker=word.speaker,
    )


def _seconds_to_microseconds(value: float) -> int:
    return round(value * 1_000) * 1_000
