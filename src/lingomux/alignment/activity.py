from __future__ import annotations

import array
import math
import wave
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import InvalidInputError
from lingomux.subtitles import SubtitleCue, TimedDocument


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


class ActivityAlignment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    offset_us: int
    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    second_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_margin: float = Field(ge=0, le=1, allow_inf_nan=False)
    evaluated_offsets: int = Field(gt=0)
    window_us: int = Field(gt=0)
    ambiguity_radius_us: int = Field(ge=0)


class ActivitySyncResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    document: TimedDocument
    alignment: ActivityAlignment
    dropped_cue_count: int = Field(ge=0)
    clipped_cue_count: int = Field(ge=0)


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


def align_activity_profiles(
    audio: ActivityProfile,
    subtitle: ActivityProfile,
    *,
    search_us: int = 30_000_000,
    ambiguity_radius_us: int = 1_000_000,
) -> ActivityAlignment:
    if audio.window_us != subtitle.window_us:
        raise InvalidInputError("Audio and subtitle activity windows must match")
    if search_us < 0:
        raise InvalidInputError("Activity alignment search range cannot be negative")
    if ambiguity_radius_us < audio.window_us:
        raise InvalidInputError("Activity ambiguity radius must be at least one window")
    search_windows = search_us // audio.window_us
    scores = [
        (shift, _activity_f1(audio.active, subtitle.active, shift))
        for shift in range(-search_windows, search_windows + 1)
    ]
    ranked = sorted(scores, key=lambda item: (-item[1], abs(item[0]), item[0]))
    best_shift, best_score = ranked[0]
    ambiguity_windows = math.ceil(ambiguity_radius_us / audio.window_us)
    alternatives = [
        score for shift, score in ranked[1:] if abs(shift - best_shift) >= ambiguity_windows
    ]
    second_score = max(alternatives, default=0.0)
    return ActivityAlignment(
        offset_us=best_shift * audio.window_us,
        score=best_score,
        second_score=second_score,
        confidence_margin=max(0.0, best_score - second_score),
        evaluated_offsets=len(scores),
        window_us=audio.window_us,
        ambiguity_radius_us=ambiguity_radius_us,
    )


def require_activity_alignment(
    report: ActivityAlignment,
    *,
    minimum_score: float = 0.45,
    minimum_margin: float = 0.05,
) -> ActivityAlignment:
    for value, label in (
        (minimum_score, "minimum activity score"),
        (minimum_margin, "minimum activity margin"),
    ):
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise InvalidInputError(f"{label.capitalize()} must be a finite number from 0 to 1")
    if report.score < minimum_score:
        raise InvalidInputError(
            f"Audio activity score is {report.score:.3f}; at least {minimum_score:.3f} is required"
        )
    if report.confidence_margin < minimum_margin:
        raise InvalidInputError(
            f"Audio activity margin is {report.confidence_margin:.3f}; "
            f"at least {minimum_margin:.3f} is required"
        )
    return report


def apply_activity_alignment(
    document: TimedDocument,
    alignment: ActivityAlignment,
) -> ActivitySyncResult:
    cues: list[SubtitleCue] = []
    dropped = 0
    clipped = 0
    for cue in document.cues:
        start = cue.start_us + alignment.offset_us
        end = cue.end_us + alignment.offset_us
        if end <= 0:
            dropped += 1
            continue
        if start < 0:
            start = 0
            clipped += 1
        if end <= start:
            dropped += 1
            continue
        cues.append(cue.model_copy(update={"start_us": start, "end_us": end}))
    if not cues:
        raise InvalidInputError("Audio alignment removed every subtitle cue")
    return ActivitySyncResult(
        document=TimedDocument(language=document.language, cues=cues),
        alignment=alignment,
        dropped_cue_count=dropped,
        clipped_cue_count=clipped,
    )


def _activity_f1(audio: tuple[bool, ...], subtitle: tuple[bool, ...], shift: int) -> float:
    true_positive = 0
    false_positive = 0
    false_negative = 0
    for index, is_active in enumerate(subtitle):
        if not is_active:
            continue
        audio_index = index + shift
        matches = 0 <= audio_index < len(audio) and audio[audio_index]
        true_positive += int(matches)
        false_positive += int(not matches)
    for audio_index, is_active in enumerate(audio):
        if not is_active:
            continue
        subtitle_index = audio_index - shift
        matches = 0 <= subtitle_index < len(subtitle) and subtitle[subtitle_index]
        false_negative += int(not matches)
    denominator = 2 * true_positive + false_positive + false_negative
    return 2 * true_positive / denominator if denominator else 0.0
