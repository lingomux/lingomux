from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest


def _media_with_subtitle(tmp_path: Path, *, cue_end: str) -> Path:
    subtitle = tmp_path / "english.srt"
    subtitle.write_text(
        f"1\n00:00:00,000 --> {cue_end}\nGenerated subtitle text.\n",
        encoding="utf-8",
    )
    media = tmp_path / "source.mkv"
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
            "color=size=160x90:rate=10:duration=2",
            "-i",
            str(subtitle),
            "-map",
            "0:v",
            "-map",
            "1:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:0",
            "title=English",
            str(media),
        ),
        check=True,
    )
    return media


@pytest.mark.integration
def test_module_cli_validates_an_embedded_text_track(tmp_path: Path) -> None:
    media = _media_with_subtitle(tmp_path, cue_end="00:00:01,500")

    completed = subprocess.run(
        (sys.executable, "-m", "lingomux", "validate", str(media), "-t", "1", "--json"),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    payload = cast(dict[str, Any], json.loads(completed.stdout))

    assert completed.returncode == 0
    assert completed.stderr == ""
    assert payload["passed"] is True
    assert payload["stream_index"] == 1
    assert payload["language"] == "en"
    assert cast(dict[str, Any], payload["lint"])["cue_count"] == 1


@pytest.mark.integration
def test_module_cli_strict_validation_exits_two_for_warnings(tmp_path: Path) -> None:
    media = _media_with_subtitle(tmp_path, cue_end="00:00:00,100")

    completed = subprocess.run(
        (
            sys.executable,
            "-m",
            "lingomux",
            "validate",
            str(media),
            "-t",
            "1",
            "--strict",
            "--json",
        ),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    payload = cast(dict[str, Any], json.loads(completed.stdout))

    assert completed.returncode == 2
    assert payload["passed"] is False
    issues = cast(list[dict[str, Any]], cast(dict[str, Any], payload["lint"])["issues"])
    assert "short-duration" in {issue["code"] for issue in issues}
