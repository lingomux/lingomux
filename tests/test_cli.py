import subprocess
import sys
from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.doctor import ToolStatus
from lingomux.media.models import MediaReport

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.startswith("lingomux ")


def test_doctor_json(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lingomux.cli.collect_tool_status",
        lambda: [
            ToolStatus(
                name="ffmpeg",
                required=True,
                available=True,
                path="/usr/bin/ffmpeg",
                version="ffmpeg version test",
            )
        ],
    )

    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0
    assert '"available": true' in result.stdout


def test_doctor_fails_when_required_tool_is_missing(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lingomux.cli.collect_tool_status",
        lambda: [ToolStatus(name="ffprobe", required=True, available=False)],
    )

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 1
    assert "not found" in result.stdout


def test_inspect_displays_zero_duration(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "empty.mkv"
    media.write_bytes(b"media")

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            duration_seconds=0.0,
        )

    monkeypatch.setattr("lingomux.cli.probe_media", fake_probe)

    result = runner.invoke(app, ["inspect", str(media)])

    assert result.exit_code == 0
    assert "duration   0.000 seconds" in result.stdout


def test_lint_rejects_an_empty_subtitle(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(app, ["lint", str(subtitle)])

    assert result.exit_code == 2
    assert "empty-document" in result.stdout
    assert "cue None" not in result.stdout


def test_translate_rejects_an_empty_subtitle_without_writing(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
        ],
    )

    assert result.exit_code == 1
    assert "blocking lint errors" in result.stderr
    assert not output.exists()


def test_translate_lints_source_before_provider_work(tmp_path: Path) -> None:
    subtitle = tmp_path / "overlap.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nFirst\n\n2\n00:00:01,000 --> 00:00:03,000\nSecond\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
        ],
    )

    assert result.exit_code == 1
    assert "Source subtitle has 1 blocking lint errors" in result.stderr
    assert not output.exists()


def test_translate_cannot_overwrite_media_output(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "movie.mkv"
    subtitle.write_text("", encoding="utf-8")
    output.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert ".srt extension" in result.stderr
    assert output.read_bytes() == b"media"


def test_translate_preflights_an_input_collision(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(subtitle),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert "cannot replace an input" in result.stderr
    assert subtitle.read_text(encoding="utf-8") == ""


def test_run_cannot_replace_its_glossary(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    glossary = tmp_path / "terms.json"
    media.write_bytes(b"media")
    glossary.write_text("{}", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "--output",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "unused",
            "--allow-network",
            "--glossary",
            str(glossary),
            "--manifest-output",
            str(glossary),
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert "cannot replace an input" in result.stderr
    assert glossary.read_text(encoding="utf-8") == "{}"


def test_verify_rejects_nonfinite_decode_seconds(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    output = tmp_path / "output.mkv"
    source.write_bytes(b"source")
    output.write_bytes(b"output")

    result = runner.invoke(
        app,
        [
            "verify",
            str(source),
            str(output),
            "--language",
            "fa",
            "--title",
            "Persian",
            "--decode-seconds",
            "nan",
        ],
    )

    assert result.exit_code == 1
    assert "finite nonnegative" in result.stderr


def test_run_rejects_nonfinite_decode_seconds(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    media.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "--output",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "unused",
            "--allow-network",
            "--decode-seconds",
            "nan",
        ],
    )

    assert result.exit_code == 1
    assert "finite nonnegative" in result.stderr


def test_sync_rejects_nonfinite_minimum_coverage(tmp_path: Path) -> None:
    reference = tmp_path / "reference.srt"
    candidate = tmp_path / "candidate.srt"
    reference.write_text("", encoding="utf-8")
    candidate.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(tmp_path / "output.srt"),
            "--minimum-coverage",
            "nan",
        ],
    )

    assert result.exit_code == 1
    assert "finite number from 0 to 1" in result.stderr


def test_module_cli_writes_a_unicode_output_path(tmp_path: Path) -> None:
    subtitle_text = """1
00:00:01,000 --> 00:00:02,000
First line

2
00:00:03,000 --> 00:00:04,000
Second line

3
00:00:05,000 --> 00:00:06,000
Third line
"""
    reference = tmp_path / "reference.srt"
    candidate = tmp_path / "candidate.srt"
    output = tmp_path / "زیرنویس.srt"
    reference.write_text(subtitle_text, encoding="utf-8")
    candidate.write_text(subtitle_text, encoding="utf-8")

    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "lingomux",
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(output),
        ),
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="strict",
    )

    assert result.returncode == 0, result.stderr
    assert str(output.resolve()) in result.stdout
    assert output.is_file()
