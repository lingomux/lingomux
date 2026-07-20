from __future__ import annotations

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
