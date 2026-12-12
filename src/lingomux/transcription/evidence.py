from __future__ import annotations

import unicodedata
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class WordTimingStatus(StrEnum):
    ALIGNED = "aligned"
    INTERPOLATED = "interpolated"
    UNKNOWN = "unknown"


class SpeechBackend(StrEnum):
    OPENAI_WHISPER = "openai-whisper"
    FASTER_WHISPER = "faster-whisper"
    WHISPERX = "whisperx"


class WordTiming(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=500)
    start_us: int | None = Field(default=None, ge=0)
    end_us: int | None = Field(default=None, ge=0)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    status: WordTimingStatus
    speaker: str | None = Field(default=None, max_length=100)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("word text cannot be blank")
        if any(unicodedata.category(character) == "Cc" for character in normalized):
            raise ValueError("word text cannot contain control characters")
        return normalized

    @field_validator("speaker")
    @classmethod
    def validate_speaker(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("speaker cannot be blank")
        return normalized

    @model_validator(mode="after")
    def validate_timing(self) -> WordTiming:
        if (self.start_us is None) != (self.end_us is None):
            raise ValueError("word timing requires both start and end")
        if self.start_us is not None and self.end_us is not None and self.end_us <= self.start_us:
            raise ValueError("word end must be after its start")
        if self.status is WordTimingStatus.ALIGNED and self.start_us is None:
            raise ValueError("aligned words require timing")
        if self.status is WordTimingStatus.UNKNOWN and self.start_us is not None:
            raise ValueError("unknown words cannot claim timing")
        return self


class SegmentEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cue_id: str = Field(min_length=1, max_length=100)
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=20_000)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    no_speech_probability: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    words: tuple[WordTiming, ...] = ()

    @model_validator(mode="after")
    def validate_segment(self) -> SegmentEvidence:
        if self.end_us <= self.start_us:
            raise ValueError("segment end must be after its start")
        for word in self.words:
            if word.start_us is None or word.end_us is None:
                continue
            if word.start_us < self.start_us or word.end_us > self.end_us:
                raise ValueError("timed words must stay inside their segment")
        return self


class TranscriptionEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    backend: SpeechBackend
    model: str = Field(min_length=1, max_length=500)
    model_revision: str | None = Field(default=None, max_length=500)
    device: str = Field(min_length=1, max_length=100)
    compute_type: str | None = Field(default=None, max_length=100)
    language: str = Field(min_length=2, max_length=100)
    language_probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    language_override: str | None = Field(default=None, min_length=2, max_length=100)
    vad_enabled: bool | None = None
    audio_duration_us: int | None = Field(default=None, ge=0)
    vad_speech_duration_us: int | None = Field(default=None, ge=0)
    segments: tuple[SegmentEvidence, ...]

    @property
    def words(self) -> tuple[WordTiming, ...]:
        return tuple(word for segment in self.segments for word in segment.words)

    @property
    def timed_word_coverage(self) -> float:
        words = self.words
        if not words:
            return 0.0
        timed = sum(word.start_us is not None for word in words)
        return timed / len(words)

    @model_validator(mode="after")
    def validate_segments(self) -> TranscriptionEvidence:
        previous_start = -1
        identifiers: set[str] = set()
        for segment in self.segments:
            if segment.cue_id in identifiers:
                raise ValueError("segment cue IDs must be unique")
            if segment.start_us < previous_start:
                raise ValueError("segments must be ordered by start time")
            identifiers.add(segment.cue_id)
            previous_start = segment.start_us
        if (
            self.audio_duration_us is not None
            and self.vad_speech_duration_us is not None
            and self.vad_speech_duration_us > self.audio_duration_us
        ):
            raise ValueError("VAD speech duration cannot exceed audio duration")
        return self
