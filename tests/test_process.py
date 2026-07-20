import subprocess
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import ExternalToolError
from lingomux.process import run_command


def test_run_command_captures_output() -> None:
    result = run_command((Path(__import__("sys").executable), "-c", "print('ready')"))

    assert result.stdout == "ready\n"
    assert result.stderr == ""


def test_run_command_reports_failure() -> None:
    with pytest.raises(ExternalToolError, match="exited with code 3"):
        run_command((__import__("sys").executable, "-c", "raise SystemExit(3)"))


def test_run_command_truncates_large_error_output() -> None:
    with pytest.raises(ExternalToolError) as captured:
        run_command(
            (
                __import__("sys").executable,
                "-c",
                "import sys; sys.stderr.write('x' * 5000); raise SystemExit(3)",
            )
        )

    assert "[truncated]" in str(captured.value)
    assert len(str(captured.value)) < 2_200


def test_run_command_wraps_launch_errors(monkeypatch: MonkeyPatch) -> None:
    def deny_launch(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("fixture denied")

    monkeypatch.setattr("lingomux.process.subprocess.run", deny_launch)

    with pytest.raises(ExternalToolError, match="Cannot start command tool"):
        run_command(("tool", "--version"))


def test_run_command_reports_a_missing_executable(monkeypatch: MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr("lingomux.process.subprocess.run", missing)

    with pytest.raises(ExternalToolError, match="Required command was not found: tool"):
        run_command(("tool",))


def test_run_command_reports_a_timeout(monkeypatch: MonkeyPatch) -> None:
    def timeout(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="tool", timeout=3)

    monkeypatch.setattr("lingomux.process.subprocess.run", timeout)

    with pytest.raises(ExternalToolError, match="timed out after 3 seconds"):
        run_command(("tool",), timeout=3)
