from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BitmapSubtitleCodec(StrEnum):
    PGS = "hdmv_pgs_subtitle"
    DVB = "dvb_subtitle"
    VOBSUB = "dvd_subtitle"
    XSUB = "xsub"


class BitmapCueImage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    stream_index: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    @model_validator(mode="after")
    def require_positive_duration(self) -> BitmapCueImage:
        if self.end_us <= self.start_us:
            raise ValueError("bitmap cue must end after it starts")
        return self


class OcrCue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=10_000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_image: Path

    @model_validator(mode="after")
    def validate_cue(self) -> OcrCue:
        if self.end_us <= self.start_us:
            raise ValueError("OCR cue must end after it starts")
        if not self.text.strip():
            raise ValueError("OCR cue text cannot be blank")
        return self


class BitmapOcrReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    codec: BitmapSubtitleCodec
    language: str = Field(min_length=2, max_length=64)
    stream_index: int = Field(ge=0)
    image_count: int = Field(ge=0)
    recognized_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    cues: tuple[OcrCue, ...]

    @model_validator(mode="after")
    def validate_counts(self) -> BitmapOcrReport:
        if self.recognized_count != len(self.cues):
            raise ValueError("recognized OCR count must match the cue count")
        if self.recognized_count + self.rejected_count != self.image_count:
            raise ValueError("OCR image counts must balance")
        return self
