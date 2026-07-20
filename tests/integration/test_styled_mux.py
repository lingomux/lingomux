from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from lingomux.media import mux_subtitle, probe_media
from lingomux.process import run_command
from lingomux.subtitles import AssStyle, read_srt, write_ass

pytestmark = pytest.mark.integration


def test_mux_preserves_a_styled_ass_track(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    source = tmp_path / "source.mkv"
    srt = tmp_path / "source.srt"
    styled = tmp_path / "styled.ass"
    output = tmp_path / "output.mkv"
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
    srt.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\nStyled subtitle.\n",
        encoding="utf-8",
    )
    write_ass(
        read_srt(srt, language="en"),
        styled,
        style=AssStyle(font_name="Inter", font_size=56, alignment=8),
    )

    result = mux_subtitle(
        source,
        styled,
        output=output,
        language="en",
        title="Styled English",
    )

    report = probe_media(output)
    subtitle_streams = report.streams_of_type("subtitle")
    assert result.verification.passed
    assert len(subtitle_streams) == 1
    assert subtitle_streams[0].codec == "ass"
