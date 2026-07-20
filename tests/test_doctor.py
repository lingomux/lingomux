from pathlib import Path

from pytest import MonkeyPatch

from lingomux.doctor import collect_tool_status
from lingomux.errors import ExternalToolError
from lingomux.process import CommandResult


def test_doctor_uses_tool_specific_version_options(monkeypatch: MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    def fake_find(name: str) -> Path:
        return Path(name)

    def fake_run(args: tuple[Path, str], *, timeout: float) -> CommandResult:
        del timeout
        calls.append((str(args[0]), args[1]))
        return CommandResult(args=(str(args[0]), args[1]), stdout=f"{args[0]} test\n", stderr="")

    monkeypatch.setattr("lingomux.doctor.find_executable", fake_find)
    monkeypatch.setattr("lingomux.doctor.run_command", fake_run)

    statuses = collect_tool_status()

    assert calls == [
        ("ffmpeg", "-version"),
        ("ffprobe", "-version"),
        ("mkvmerge", "--version"),
        ("whisper", "--help"),
    ]
    assert all(status.version is not None for status in statuses)


def test_optional_tool_version_failure_does_not_abort(monkeypatch: MonkeyPatch) -> None:
    def fake_find(name: str) -> Path:
        return Path(name)

    def fake_run(args: tuple[Path, str], *, timeout: float) -> CommandResult:
        del timeout
        if args[0] in {Path("mkvmerge"), Path("whisper")}:
            raise ExternalToolError("fixture version failure")
        return CommandResult(args=(str(args[0]), args[1]), stdout="tool test\n", stderr="")

    monkeypatch.setattr("lingomux.doctor.find_executable", fake_find)
    monkeypatch.setattr("lingomux.doctor.run_command", fake_run)

    statuses = collect_tool_status()
    mkvmerge = next(status for status in statuses if status.name == "mkvmerge")
    whisper = next(status for status in statuses if status.name == "whisper")

    assert mkvmerge.available
    assert mkvmerge.version is None
    assert whisper.available
    assert whisper.version is None
