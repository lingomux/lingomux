from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

from lingomux.languages import normalize_language_tag


class SubtitleCue(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_interval(self) -> SubtitleCue:
        if self.end_us <= self.start_us:
            raise ValueError("cue end must be after cue start")
        if self.id != self.id.strip() or any(
            unicodedata.category(character) in {"Cc", "Zl", "Zp"} for character in self.id
        ):
            raise ValueError("cue ID must be a single trimmed line")
        if not self.text.strip():
            raise ValueError("cue text cannot be blank")
        has_unsafe_control = any(
            (unicodedata.category(character) == "Cc" and character not in {"\t", "\n"})
            or unicodedata.category(character) in {"Zl", "Zp"}
            for character in self.text
        )
        if has_unsafe_control or any(not line.strip() for line in self.text.split("\n")):
            raise ValueError("cue text contains an unsafe control, separator, or blank line")
        return self

    @property
    def duration_us(self) -> int:
        return self.end_us - self.start_us


def _freeze_cues(value: Sequence[SubtitleCue]) -> Sequence[SubtitleCue]:
    return tuple(value)


ImmutableSubtitleCues = Annotated[Sequence[SubtitleCue], AfterValidator(_freeze_cues)]


class TimedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    language: str = "und"
    cues: ImmutableSubtitleCues = Field(default_factory=tuple, validate_default=True)

    @field_serializer("cues")
    def serialize_cues(self, value: Sequence[SubtitleCue]) -> list[SubtitleCue]:
        return list(value)

    @model_validator(mode="after")
    def validate_document(self) -> TimedDocument:
        normalized = normalize_language_tag(self.language)
        if normalized != self.language:
            object.__setattr__(self, "language", normalized)
        cue_ids = [cue.id for cue in self.cues]
        if len(cue_ids) != len(set(cue_ids)):
            raise ValueError("cue IDs must be unique")
        return self

    @property
    def duration_us(self) -> int:
        return max((cue.end_us for cue in self.cues), default=0)
