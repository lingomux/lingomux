from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import InvalidInputError


class ActivityProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    window_us: int = Field(ge=10_000, le=5_000_000)
    active: tuple[bool, ...]
    source: str = Field(min_length=1, max_length=100)

    @property
    def duration_us(self) -> int:
        return len(self.active) * self.window_us

    @property
    def active_ratio(self) -> float:
        if not self.active:
            return 0.0
        return sum(self.active) / len(self.active)

    @model_validator(mode="after")
    def validate_profile(self) -> ActivityProfile:
        if not self.active:
            raise ValueError("activity profile cannot be empty")
        return self


def activity_profile(
    active: tuple[bool, ...],
    *,
    window_us: int = 100_000,
    source: str,
) -> ActivityProfile:
    try:
        return ActivityProfile(window_us=window_us, active=active, source=source)
    except ValueError as error:
        raise InvalidInputError("Cannot build activity profile") from error
