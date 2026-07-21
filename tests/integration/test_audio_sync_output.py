import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from lingomux.alignment import synchronize_subtitle_to_audio

pytestmark = pytest.mark.integration


def test_audio_sync_recovers_generated_offset(tmp_path: Path) -> None:
    audio = tmp_path / "activity.wav"
    sample_rate = 16_000
    samples: list[int] = []
    for index in range(sample_rate * 8):
        time_seconds = index / sample_rate
        active = 2 <= time_seconds < 3 or 5 <= time_seconds < 6
        sample = round(10_000 * math.sin(2 * math.pi * 440 * time_seconds)) if active else 0
        samples.append(sample)
    with wave.open(str(audio), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    media = tmp_path / "activity.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=25:d=8",
            "-i",
            str(audio),
            "-c:v",
            "libx264",
            "-c:a",
            "flac",
            "-metadata:s:a:0",
            "language=eng",
            "-shortest",
            str(media),
        ),
        check=True,
    )
    subtitle = tmp_path / "activity.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nFirst signal\n\n"
        "2\n00:00:04,000 --> 00:00:05,000\nSecond signal\n",
        encoding="utf-8",
    )
    output = tmp_path / "activity.synced.srt"

    report = synchronize_subtitle_to_audio(
        media,
        subtitle,
        output=output,
        language="en",
        window_us=100_000,
        subtitle_padding_us=0,
        search_us=2_000_000,
        ambiguity_radius_us=500_000,
        minimum_score=0.9,
        minimum_margin=0.05,
    )

    assert report.alignment.offset_us == 1_000_000
    rendered = output.read_text(encoding="utf-8")
    assert "00:00:02,000 --> 00:00:03,000" in rendered
    assert "00:00:05,000 --> 00:00:06,000" in rendered
