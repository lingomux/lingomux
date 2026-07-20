from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lingomux.media import probe_media

pytestmark = pytest.mark.integration


def test_demo_builder_creates_documented_streams(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    repository = Path(__file__).resolve().parents[2]
    output = tmp_path / "demo.mkv"

    subprocess.run(
        (
            sys.executable,
            str(repository / "examples" / "demo" / "build_demo.py"),
            "--output",
            str(output),
        ),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )

    report = probe_media(output)
    assert [stream.kind for stream in report.streams] == ["video", "audio", "subtitle"]
    assert report.streams[2].language == "eng"
    assert report.streams[2].title == "English"


def test_demo_builder_replaces_an_existing_output(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    repository = Path(__file__).resolve().parents[2]
    output = tmp_path / "demo.mkv"
    output.write_bytes(b"old media")

    subprocess.run(
        (
            sys.executable,
            str(repository / "examples" / "demo" / "build_demo.py"),
            "--output",
            str(output),
            "--overwrite",
        ),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )

    report = probe_media(output)
    assert [stream.kind for stream in report.streams] == ["video", "audio", "subtitle"]
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_demo_builder_preserves_output_after_ffmpeg_failure(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[2]
    output = tmp_path / "demo.mkv"
    output.write_bytes(b"old media")
    fake_tools = tmp_path / "fake-tools"
    fake_tools.mkdir()
    fake_ffmpeg = fake_tools / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    shutil.copy2(sys.executable, fake_ffmpeg)
    fake_ffmpeg.chmod(0o755)
    environment = os.environ.copy()
    environment["PATH"] = str(fake_tools)

    result = subprocess.run(
        (
            sys.executable,
            str(repository / "examples" / "demo" / "build_demo.py"),
            "--output",
            str(output),
            "--overwrite",
        ),
        check=False,
        capture_output=True,
        encoding="utf-8",
        env=environment,
    )

    assert result.returncode != 0
    assert output.read_bytes() == b"old media"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
