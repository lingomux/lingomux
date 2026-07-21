from __future__ import annotations

import array
import math
import wave
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import InvalidInputError
from lingomux.subtitles import TimedDocument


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


class WaveEnergyProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    activity: ActivityProfile
    rms: tuple[float, ...]
    threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    sample_rate_hz: int = Field(gt=0)


def measure_wave_activity(
    path: Path,
    *,
    window_us: int = 100_000,
    minimum_rms: float = 0.015,
) -> WaveEnergyProfile:
    if not math.isfinite(minimum_rms) or not 0 <= minimum_rms <= 1:
        raise InvalidInputError("Minimum audio RMS must be a finite number from 0 to 1")
    try:
        with wave.open(str(path), "rb") as source:
            if source.getnchannels() != 1:
                raise InvalidInputError("Audio activity requires mono PCM")
            if source.getsampwidth() != 2:
                raise InvalidInputError("Audio activity requires 16-bit PCM")
            sample_rate = source.getframerate()
            frames_per_window = max(1, round(sample_rate * window_us / 1_000_000))
            values: list[float] = []
            while frames := source.readframes(frames_per_window):
                samples = array.array("h")
                samples.frombytes(frames)
                if not samples:
                    break
                square_mean = sum(sample * sample for sample in samples) / len(samples)
                values.append(math.sqrt(square_mean) / 32_768)
    except (OSError, EOFError, wave.Error) as error:
        raise InvalidInputError(f"Cannot read PCM audio activity: {path}") from error
    if not values:
        raise InvalidInputError("PCM audio contains no samples")
    active = tuple(value >= minimum_rms for value in values)
    return WaveEnergyProfile(
        activity=activity_profile(active, window_us=window_us, source="audio-rms"),
        rms=tuple(values),
        threshold=minimum_rms,
        sample_rate_hz=sample_rate,
    )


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


def subtitle_activity(
    document: TimedDocument,
    *,
    window_us: int = 100_000,
    padding_us: int = 100_000,
) -> ActivityProfile:
    if not 10_000 <= window_us <= 5_000_000:
        raise InvalidInputError("Subtitle activity window must be from 10 ms to 5 seconds")
    if padding_us < 0:
        raise InvalidInputError("Subtitle activity padding cannot be negative")
    if not document.cues:
        raise InvalidInputError("Subtitle activity requires at least one cue")
    duration_us = document.duration_us + padding_us
    window_count = max(1, math.ceil(duration_us / window_us))
    active = [False] * window_count
    for cue in document.cues:
        start = max(0, cue.start_us - padding_us)
        end = cue.end_us + padding_us
        first = start // window_us
        last = min(window_count - 1, max(first, (end - 1) // window_us))
        for index in range(first, last + 1):
            active[index] = True
    return activity_profile(tuple(active), window_us=window_us, source="subtitle-cues")
