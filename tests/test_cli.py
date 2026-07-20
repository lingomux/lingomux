from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.doctor import ToolStatus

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


def test_lint_rejects_an_empty_subtitle(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(app, ["lint", str(subtitle)])

    assert result.exit_code == 2
    assert "empty-document" in result.stdout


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
