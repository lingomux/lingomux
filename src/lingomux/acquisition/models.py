from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Annotated, Literal, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

T = TypeVar("T")


def _freeze_sequence(value: Sequence[T]) -> Sequence[T]:
    return tuple(value)


class MediaHash(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    algorithm: Literal["sha256", "opensubtitles"] = "sha256"
    digest: str = Field(min_length=16, max_length=64)

    @model_validator(mode="after")
    def validate_digest(self) -> MediaHash:
        expected_length = 64 if self.algorithm == "sha256" else 16
        if len(self.digest) != expected_length or re.fullmatch(r"[0-9a-f]+", self.digest) is None:
            raise ValueError(
                f"{self.algorithm} digest must be {expected_length} lowercase hex digits"
            )
        return self


class FrameRate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)

    @property
    def frames_per_second(self) -> float:
        return self.numerator / self.denominator


class MediaIdentityEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=500)
    source: str = Field(min_length=1, max_length=200)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("field", "value", "source")
    @classmethod
    def trim_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("identity evidence text cannot be blank")
        return normalized


ImmutableMediaHashes = Annotated[Sequence[MediaHash], AfterValidator(_freeze_sequence)]
ImmutableIdentityEvidence = Annotated[
    Sequence[MediaIdentityEvidence], AfterValidator(_freeze_sequence)
]


class MediaIdentity(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str = Field(min_length=1, max_length=500)
    year: int | None = Field(default=None, ge=1878, le=9999)
    season: int | None = Field(default=None, ge=0)
    episode: int | None = Field(default=None, ge=0)
    duration_us: int | None = Field(default=None, gt=0)
    file_size_bytes: int | None = Field(default=None, gt=0)
    hashes: ImmutableMediaHashes = Field(default_factory=tuple, validate_default=True)
    release_group: str | None = Field(default=None, max_length=200)
    frame_rate: FrameRate | None = None
    edition: str | None = Field(default=None, max_length=200)
    evidence: ImmutableIdentityEvidence = Field(default_factory=tuple, validate_default=True)

    @field_validator("title")
    @classmethod
    def trim_title(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("media title cannot be blank")
        return normalized

    @field_validator("release_group", "edition")
    @classmethod
    def trim_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("optional identity text cannot be blank")
        return normalized

    @model_validator(mode="after")
    def reject_duplicate_hashes(self) -> MediaIdentity:
        algorithms = [item.algorithm for item in self.hashes]
        if len(algorithms) != len(set(algorithms)):
            raise ValueError("media hashes must use unique algorithms")
        return self

    @field_serializer("hashes", "evidence")
    def serialize_sequences(self, value: Sequence[BaseModel]) -> list[BaseModel]:
        return list(value)
