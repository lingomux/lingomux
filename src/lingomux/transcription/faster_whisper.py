from __future__ import annotations

import json
import math
from pathlib import Path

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

MAXIMUM_FASTER_WHISPER_JSON_BYTES = 100_000_000


class FasterWordPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    word: str = Field(min_length=1, max_length=500)
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_interval(self) -> FasterWordPayload:
        if (self.start is None) != (self.end is None):
            raise ValueError("word timing requires both start and end")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("word end must be after its start")
        return self


class FasterSegmentPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=20_000)
    avg_logprob: float | None = Field(default=None, allow_inf_nan=False)
    no_speech_probability: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    words: tuple[FasterWordPayload, ...] = ()

    @model_validator(mode="after")
    def validate_interval(self) -> FasterSegmentPayload:
        if self.end <= self.start:
            raise ValueError("segment end must be after its start")
        return self


class FasterWhisperPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str = Field(min_length=1, max_length=500)
    model_revision: str | None = Field(default=None, max_length=500)
    device: str = Field(min_length=1, max_length=100)
    compute_type: str | None = Field(default=None, max_length=100)
    language: str = Field(min_length=2, max_length=100)
    language_probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    language_override: str | None = Field(default=None, min_length=2, max_length=100)
    vad_filter: bool | None = None
    audio_duration: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    vad_speech_duration: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    segments: tuple[FasterSegmentPayload, ...]


class FasterWhisperResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    document: TimedDocument
    evidence: TranscriptionEvidence


def read_faster_whisper_json(path: Path) -> FasterWhisperResult:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_FASTER_WHISPER_JSON_BYTES + 1)
        if len(raw_content) > MAXIMUM_FASTER_WHISPER_JSON_BYTES:
            raise TranscriptionError("faster-whisper JSON exceeds the 100 MB input limit")
        payload: object = json.loads(raw_content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TranscriptionError(f"Cannot read faster-whisper JSON: {path}") from error
    return parse_faster_whisper_payload(payload)


def parse_faster_whisper_payload(payload: object) -> FasterWhisperResult:
    try:
        parsed = FasterWhisperPayload.model_validate(payload)
    except ValidationError as error:
        raise TranscriptionError("faster-whisper returned invalid transcription data") from error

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
                    confidence=_log_probability(segment.avg_logprob),
                    no_speech_probability=segment.no_speech_probability,
                    words=words,
                )
            )
        document = TimedDocument(language=language, cues=cues)
        evidence = TranscriptionEvidence(
            backend=SpeechBackend.FASTER_WHISPER,
            model=parsed.model,
            model_revision=parsed.model_revision,
            device=parsed.device,
            compute_type=parsed.compute_type,
            language=language,
            language_probability=parsed.language_probability,
            language_override=(
                normalize_language_tag(parsed.language_override)
                if parsed.language_override is not None
                else None
            ),
            vad_enabled=parsed.vad_filter,
            audio_duration_us=(
                _seconds_to_microseconds(parsed.audio_duration)
                if parsed.audio_duration is not None
                else None
            ),
            vad_speech_duration_us=(
                _seconds_to_microseconds(parsed.vad_speech_duration)
                if parsed.vad_speech_duration is not None
                else None
            ),
            segments=tuple(evidence_segments),
        )
    except ValidationError as error:
        raise TranscriptionError("faster-whisper returned unusable cue timing") from error
    return FasterWhisperResult(document=document, evidence=evidence)


def _word_evidence(word: FasterWordPayload) -> WordTiming:
    status = WordTimingStatus.ALIGNED if word.start is not None else WordTimingStatus.UNKNOWN
    return WordTiming(
        text=word.word,
        start_us=_seconds_to_microseconds(word.start) if word.start is not None else None,
        end_us=_seconds_to_microseconds(word.end) if word.end is not None else None,
        confidence=word.probability,
        status=status,
    )


def _seconds_to_microseconds(value: float) -> int:
    return round(value * 1_000) * 1_000


def _log_probability(value: float | None) -> float | None:
    if value is None:
        return None
    return min(1.0, math.exp(value))
