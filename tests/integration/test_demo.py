from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from lingomux.media import probe_media

pytestmark = pytest.mark.integration


def test_documented_demo_creates_and_verifies_selectable_tracks(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    repository = Path(__file__).resolve().parents[2]
    demo = repository / "examples" / "demo"
    source = tmp_path / "source.mkv"
    output = tmp_path / "output.fa.mkv"
    subtitle = demo / "sample.fa.srt"

    subprocess.run(
        (
            sys.executable,
            str(demo / "build_demo.py"),
            "--output",
            str(source),
        ),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )

    run_cli("mux", str(source), str(subtitle), "-l", "fa", "--title", "Persian", "-o", str(output))
    checked = run_cli(
        "verify",
        str(source),
        str(output),
        "-l",
        "fa",
        "--title",
        "Persian",
        "--subtitle",
        str(subtitle),
        "--hash-media",
        "--decode-seconds",
        "6",
        "--json",
    )
    verification = cast(dict[str, object], json.loads(checked))
    assert verification["passed"] is True

    expected = cast(
        dict[str, list[dict[str, object]]],
        json.loads((demo / "expected-streams.json").read_text(encoding="utf-8")),
    )
    for name, path in (("source", source), ("output", output)):
        actual = probe_media(path).streams
        assert len(actual) == len(expected[name])
        for stream, fields in zip(actual, expected[name], strict=True):
            payload = stream.model_dump(mode="json")
            assert {key: payload[key] for key in fields} == fields


def run_cli(*args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "lingomux", *args],
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=90,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout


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
