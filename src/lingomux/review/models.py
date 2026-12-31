from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from lingomux.subtitles import TimedDocument


class ReviewDocument(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    direction: Literal["ltr", "rtl"]
    document: TimedDocument


class ReviewSaveRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    document: TimedDocument


class ReviewSaveResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    cue_count: int = Field(ge=0)
