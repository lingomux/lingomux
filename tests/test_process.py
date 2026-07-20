from pathlib import Path

import pytest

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
