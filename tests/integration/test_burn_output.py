from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lingomux.media import burn_subtitle, probe_media
from lingomux.process import run_command
from lingomux.subtitles import AssStyle

pytestmark = pytest.mark.integration


def test_burn_subtitle_draws_text_and_keeps_audio_tracks(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    source = tmp_path / "source with spaces.mkv"
    subtitle = tmp_path / "persian source.srt"
    output = tmp_path / "burned output.mp4"
    metadata = tmp_path / "chapters.ffmetadata"
    metadata.write_text(
        ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1500\ntitle=Opening\n",
        encoding="utf-8",
    )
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
            "color=c=black:s=320x180:r=24:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:sample_rate=48000:duration=3",
            "-f",
            "ffmetadata",
            "-i",
            metadata,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map",
            "2:a:0",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "language=fra",
            "-metadata:s:a:0",
            "title=English Main",
            "-metadata:s:a:1",
            "title=French Dub",
            "-map_metadata",
            "3",
            "-map_chapters",
            "3",
            source,
        ),
        timeout=30,
    )
    subtitle.write_text(
        "1\n00:00:00,500 --> 00:00:02,500\nسلام دنیا.\n",
        encoding="utf-8",
    )

    result = burn_subtitle(
        source,
        subtitle,
        output=output,
        language="fa",
        style=AssStyle(font_size=54, opaque_box=True, margin_vertical=36),
        preset="ultrafast",
        crf=28,
        verify_seconds=1,
    )

    report = probe_media(output)
    assert result.verification.video_codec == "h264"
    assert result.verification.audio_stream_count == 2
    assert result.verification.chapter_count == 1
    assert len(report.streams_of_type("video")) == 1
    assert len(report.streams_of_type("audio")) == 2
    assert not report.streams_of_type("subtitle")
    assert [stream.language for stream in report.streams_of_type("audio")] == ["eng", "fra"]
    assert [stream.title for stream in report.streams_of_type("audio")] == [
        "English Main",
        "French Dub",
    ]
    assert report.chapters[0].title == "Opening"
    frame_hashes = _selected_frame_hashes(output)
    assert len(frame_hashes) == 2
    assert frame_hashes[0] != frame_hashes[1]

    replacement = burn_subtitle(
        source,
        subtitle,
        output=output,
        language="fa",
        style=AssStyle(font_size=54, opaque_box=True, margin_vertical=36),
        preset="ultrafast",
        crf=28,
        verify_seconds=1,
        overwrite=True,
    )
    assert replacement.verification.video_codec == "h264"
    assert Path(replacement.output) == output.resolve()


def test_burn_command_runs_end_to_end_on_one_line(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    source = tmp_path / "short source.mkv"
    subtitle = tmp_path / "short subtitle.srt"
    output = tmp_path / "short burned.mkv"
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
            "color=c=navy:s=320x180:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            source,
        ),
        timeout=30,
    )
    subtitle.write_text(
        "1\n00:00:00,200 --> 00:00:01,700\nOne line command.\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "lingomux",
            "burn",
            str(source),
            str(subtitle),
            "-o",
            str(output),
            "-q",
            "-f",
            "Arial",
            "-s",
            "44",
            "-m",
            "32",
            "--verify-seconds",
            "0.5",
        ),
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="strict",
    )

    assert result.returncode == 0, result.stderr
    assert "quality    veryfast, CRF 23" in result.stdout
    report = probe_media(output)
    assert report.streams_of_type("video")[0].codec == "h264"
    assert report.streams_of_type("audio")[0].codec == "aac"
    assert not report.streams_of_type("subtitle")


def _selected_frame_hashes(path: Path) -> list[str]:
    result = run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            "select='eq(n,2)+eq(n,24)',format=gray",
            "-fps_mode",
            "vfr",
            "-f",
            "framemd5",
            "-",
        ),
        timeout=30,
    )
    return [
        line.rsplit(",", maxsplit=1)[-1].strip()
        for line in result.stdout.splitlines()
        if line and not line.startswith("#")
    ]
