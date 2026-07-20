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
