from __future__ import annotations

import unicodedata
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class WordTimingStatus(StrEnum):
    ALIGNED = "aligned"
    INTERPOLATED = "interpolated"
    UNKNOWN = "unknown"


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
