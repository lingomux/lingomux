import struct
import wave
from pathlib import Path

import pytest

from lingomux.alignment.activity import activity_profile, measure_wave_activity, subtitle_activity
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
