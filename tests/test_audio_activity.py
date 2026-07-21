import struct
import wave
from pathlib import Path

import pytest

from lingomux.alignment.activity import (
    activity_profile,
    align_activity_profiles,
    apply_activity_alignment,
    measure_wave_activity,
    require_activity_alignment,
    subtitle_activity,
)
from lingomux.errors import InvalidInputError
from lingomux.subtitles import SubtitleCue, TimedDocument


def test_activity_profile_reports_duration_and_ratio() -> None:
    profile = activity_profile((False, True, True, False), window_us=250_000, source="audio")

    assert profile.duration_us == 1_000_000
    assert profile.active_ratio == 0.5


def test_activity_profile_rejects_empty_samples() -> None:
    with pytest.raises(InvalidInputError, match="Cannot build activity profile"):
        activity_profile((), source="audio")


def test_measure_wave_activity_detects_signal_windows(tmp_path: Path) -> None:
    audio = tmp_path / "audio.wav"
    samples = [0] * 800 + [8_000] * 800 + [0] * 800
    with wave.open(str(audio), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(8_000)
        target.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    profile = measure_wave_activity(audio, window_us=100_000)

    assert profile.sample_rate_hz == 8_000
    assert profile.activity.active == (False, True, False)
    assert profile.rms[1] > profile.threshold


def test_measure_wave_activity_rejects_invalid_threshold(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="finite number"):
        measure_wave_activity(tmp_path / "missing.wav", minimum_rms=float("nan"))


def test_subtitle_activity_marks_cue_windows() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=1_000_000, end_us=1_500_000, text="Hello")],
    )

    profile = subtitle_activity(document, window_us=100_000, padding_us=100_000)

    assert profile.active[8] is False
    assert all(profile.active[index] for index in range(9, 16))


def test_subtitle_activity_requires_cues() -> None:
    with pytest.raises(InvalidInputError, match="at least one cue"):
        subtitle_activity(TimedDocument(language="en"))


def test_activity_alignment_finds_positive_offset() -> None:
    subtitle = activity_profile(
        (False, True, True, False, False, True, False),
        window_us=100_000,
        source="subtitle",
    )
    audio = activity_profile(
        (False, False, False, True, True, False, False, True, False),
        window_us=100_000,
        source="audio",
    )

    report = align_activity_profiles(
        audio,
        subtitle,
        search_us=500_000,
        ambiguity_radius_us=100_000,
    )

    assert report.offset_us == 200_000
    assert report.score == 1.0
    assert report.evaluated_offsets == 11


def test_activity_alignment_rejects_different_windows() -> None:
    audio = activity_profile((True,), window_us=100_000, source="audio")
    subtitle = activity_profile((True,), window_us=200_000, source="subtitle")

    with pytest.raises(InvalidInputError, match="windows must match"):
        align_activity_profiles(audio, subtitle)


def test_activity_alignment_ignores_nearby_competitors() -> None:
    subtitle = activity_profile(
        (False, True, True, True, True, False),
        window_us=100_000,
        source="subtitle",
    )
    audio = activity_profile(
        (False, False, False, True, True, True, True, False),
        window_us=100_000,
        source="audio",
    )

    report = align_activity_profiles(
        audio,
        subtitle,
        search_us=500_000,
        ambiguity_radius_us=300_000,
    )

    assert report.offset_us == 200_000
    assert report.score == 1.0
    assert report.second_score < report.score


def test_activity_alignment_validates_ambiguity_radius() -> None:
    profile = activity_profile((True,), window_us=100_000, source="audio")

    with pytest.raises(InvalidInputError, match="at least one window"):
        align_activity_profiles(profile, profile, ambiguity_radius_us=50_000)


def test_activity_alignment_rejects_weak_match() -> None:
    audio = activity_profile((True, False, False, False), window_us=100_000, source="audio")
    subtitle = activity_profile(
        (False, False, False, True),
        window_us=100_000,
        source="subtitle",
    )
    report = align_activity_profiles(
        audio,
        subtitle,
        search_us=0,
        ambiguity_radius_us=100_000,
    )

    with pytest.raises(InvalidInputError, match="activity score"):
        require_activity_alignment(report)


def test_activity_alignment_rejects_repeated_pattern() -> None:
    audio = activity_profile(
        (True, False, True, False, True),
        window_us=100_000,
        source="audio",
    )
    subtitle = activity_profile((True,), window_us=100_000, source="subtitle")
    report = align_activity_profiles(
        audio,
        subtitle,
        search_us=400_000,
        ambiguity_radius_us=100_000,
    )

    with pytest.raises(InvalidInputError, match="activity margin"):
        require_activity_alignment(report, minimum_score=0, minimum_margin=0.01)


def test_apply_activity_alignment_shifts_cues() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=1_000_000, end_us=2_000_000, text="Hello")],
    )
    profile = activity_profile((True,), window_us=100_000, source="audio")
    alignment = align_activity_profiles(
        profile,
        profile,
        search_us=0,
        ambiguity_radius_us=100_000,
    ).model_copy(update={"offset_us": 500_000})

    result = apply_activity_alignment(document, alignment)

    assert result.document.cues[0].start_us == 1_500_000
    assert result.document.cues[0].end_us == 2_500_000


def test_apply_activity_alignment_clips_negative_start() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=100_000, end_us=1_000_000, text="Hello")],
    )
    profile = activity_profile((True,), window_us=100_000, source="audio")
    alignment = align_activity_profiles(
        profile,
        profile,
        search_us=0,
        ambiguity_radius_us=100_000,
    ).model_copy(update={"offset_us": -500_000})

    result = apply_activity_alignment(document, alignment)

    assert result.document.cues[0].start_us == 0
    assert result.document.cues[0].end_us == 500_000
    assert result.clipped_cue_count == 1
