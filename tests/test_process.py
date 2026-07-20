import subprocess
import sys
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import ExternalToolError
from lingomux.process import run_command, run_command_streaming_stdout


def test_run_command_captures_output() -> None:
    result = run_command((Path(sys.executable), "-c", "print('ready')"))

    assert result.stdout == "ready\n"
    assert result.stderr == ""


def test_run_command_reports_failure() -> None:
    with pytest.raises(ExternalToolError, match="exited with code 3"):
        run_command((sys.executable, "-c", "raise SystemExit(3)"))


def test_run_command_truncates_large_error_output() -> None:
    with pytest.raises(ExternalToolError) as captured:
        run_command(
            (
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('x' * 5000); raise SystemExit(3)",
            )
        )

    assert "[truncated]" in str(captured.value)
    assert len(str(captured.value)) < 2_200


def test_run_command_sanitizes_nonzero_output() -> None:
    with pytest.raises(ExternalToolError) as captured:
        run_command(
            (
                sys.executable,
                "-c",
                (
                    "import sys; sys.stderr.write('\\x1b[31mfailed\\x1b[0m\\rforged'); "
                    "raise SystemExit(3)"
                ),
            )
        )

    message = str(captured.value)
    assert "failed forged" in message
    assert "\x1b" not in message
    assert "\r" not in message


def test_run_command_rejects_oversized_stdout(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr("lingomux.process.MAXIMUM_CAPTURE_BYTES", 128)

    with pytest.raises(ExternalToolError, match="capture limit on stdout"):
        run_command((sys.executable, "-c", "import sys; sys.stdout.write('x' * 256)"))


def test_run_command_rejects_oversized_stderr(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr("lingomux.process.MAXIMUM_CAPTURE_BYTES", 128)

    with pytest.raises(ExternalToolError, match="capture limit on stderr"):
        run_command((sys.executable, "-c", "import sys; sys.stderr.write('x' * 256)"))


def test_run_command_replaces_invalid_utf8() -> None:
    result = run_command(
        (sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([255]))")
    )

    assert result.stdout == "\ufffd"


def test_run_command_wraps_launch_errors(monkeypatch: MonkeyPatch) -> None:
    def deny_launch(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("fixture denied")

    monkeypatch.setattr("lingomux.process.subprocess.Popen", deny_launch)

    with pytest.raises(ExternalToolError, match="Cannot start command tool"):
        run_command(("tool", "--version"))


def test_run_command_reports_a_missing_executable(monkeypatch: MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr("lingomux.process.subprocess.Popen", missing)

    with pytest.raises(ExternalToolError, match="Required command was not found: tool"):
        run_command(("tool",))


def test_run_command_reports_a_timeout() -> None:
    with pytest.raises(ExternalToolError, match="timed out after 0.05 seconds") as caught:
        run_command((sys.executable, "-c", "import time; time.sleep(5)"), timeout=0.05)

    assert isinstance(caught.value.__cause__, subprocess.TimeoutExpired)


def test_streaming_stdout_does_not_retain_the_capture(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr("lingomux.process.MAXIMUM_CAPTURE_BYTES", 128)
    byte_counts: list[int] = []

    run_command_streaming_stdout(
        (sys.executable, "-c", "import sys; sys.stdout.write('x' * 4096)"),
        lambda chunk: byte_counts.append(len(chunk)),
    )

    assert sum(byte_counts) == 4096


def test_streaming_stdout_propagates_a_consumer_error() -> None:
    def reject_output(_chunk: bytes) -> None:
        raise ExternalToolError("invalid streamed output")

    with pytest.raises(ExternalToolError, match="invalid streamed output"):
        run_command_streaming_stdout(
            (sys.executable, "-c", "print('output')"),
            reject_output,
        )
