from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from lingomux.media import mux_subtitle, probe_media
from lingomux.process import run_command

pytestmark = pytest.mark.integration


def test_mux_subtitle_creates_a_mov_text_mp4(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    source = tmp_path / "source.mp4"
    subtitle = tmp_path / "persian.srt"
    output = tmp_path / "output.mp4"
    run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-shortest",
            source,
        ),
        timeout=30,
    )
    subtitle.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\nآزمایش زیرنویس فارسی.\n",
        encoding="utf-8",
    )

    result = mux_subtitle(
        source,
        subtitle,
        output=output,
        language="fa",
        title="Persian",
    )

    report = probe_media(output)
    subtitle_streams = report.streams_of_type("subtitle")
    assert result.verification.passed
    assert result.container == "mp4"
    assert result.default
    assert len(subtitle_streams) == 1
    assert subtitle_streams[0].codec == "mov_text"
    assert subtitle_streams[0].language == "fas"
