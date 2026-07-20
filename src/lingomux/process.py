from __future__ import annotations

import shutil
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from io import BufferedReader
from pathlib import Path

from lingomux.errors import ExternalToolError, sanitize_external_text

MAXIMUM_ERROR_OUTPUT = 2_000
MAXIMUM_CAPTURE_BYTES = 25_000_000
READ_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class CommandResult:
    args: tuple[str, ...]
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class StreamingCommandResult:
    args: tuple[str, ...]
    stderr: str


def find_executable(name: str) -> Path | None:
    match = shutil.which(name)
    return Path(match) if match else None


def run_command(
    args: Sequence[str | Path],
    *,
    timeout: float | None = None,
) -> CommandResult:
    command = tuple(str(item) for item in args)
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except FileNotFoundError as error:
        raise ExternalToolError(f"Required command was not found: {command[0]}") from error
    except OSError as error:
        raise ExternalToolError(f"Cannot start command {command[0]}: {error}") from error

    if process.stdout is None or process.stderr is None:
        _stop_process(process)
        raise ExternalToolError(f"Cannot capture command output: {command[0]}")

    stdout = bytearray()
    stderr = bytearray()
    oversized_streams: list[str] = []
    read_errors: list[OSError] = []
    state_lock = threading.Lock()
    readers = (
        threading.Thread(
            target=_read_stream,
            args=(process, process.stdout, stdout, "stdout", oversized_streams, read_errors),
            kwargs={"state_lock": state_lock},
            daemon=True,
        ),
        threading.Thread(
            target=_read_stream,
            args=(process, process.stderr, stderr, "stderr", oversized_streams, read_errors),
            kwargs={"state_lock": state_lock},
            daemon=True,
        ),
    )
    for reader in readers:
        reader.start()

    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        _stop_process(process)
        process.wait()
        for reader in readers:
            reader.join()
        raise ExternalToolError(
            f"Command timed out after {timeout:g} seconds: {command[0]}"
        ) from error
    for reader in readers:
        reader.join()

    if oversized_streams:
        streams = " and ".join(sorted(set(oversized_streams)))
        raise ExternalToolError(
            f"{command[0]} exceeded the {MAXIMUM_CAPTURE_BYTES} byte capture limit on {streams}"
        )
    if read_errors:
        raise ExternalToolError(f"Cannot read command output: {command[0]}") from read_errors[0]

    stdout_text = _decode_output(stdout)
    stderr_text = _decode_output(stderr)

    if return_code != 0:
        detail = stderr_text.strip() or stdout_text.strip() or "no error output"
        detail = sanitize_external_text(detail, limit=MAXIMUM_ERROR_OUTPUT)
        raise ExternalToolError(f"{command[0]} exited with code {return_code}: {detail}")

    return CommandResult(args=command, stdout=stdout_text, stderr=stderr_text)


def run_command_streaming_stdout(
    args: Sequence[str | Path],
    consume_stdout: Callable[[bytes], None],
    *,
    timeout: float | None = None,
) -> StreamingCommandResult:
    command = tuple(str(item) for item in args)
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except FileNotFoundError as error:
        raise ExternalToolError(f"Required command was not found: {command[0]}") from error
    except OSError as error:
        raise ExternalToolError(f"Cannot start command {command[0]}: {error}") from error

    if process.stdout is None or process.stderr is None:
        _stop_process(process)
        raise ExternalToolError(f"Cannot capture command output: {command[0]}")

    stderr = bytearray()
    oversized_streams: list[str] = []
    read_errors: list[OSError] = []
    consumer_errors: list[Exception] = []
    state_lock = threading.Lock()
    readers = (
        threading.Thread(
            target=_consume_stream,
            args=(process, process.stdout, consume_stdout, consumer_errors),
            kwargs={"state_lock": state_lock},
            daemon=True,
        ),
        threading.Thread(
            target=_read_stream,
            args=(process, process.stderr, stderr, "stderr", oversized_streams, read_errors),
            kwargs={"state_lock": state_lock},
            daemon=True,
        ),
    )
    for reader in readers:
        reader.start()

    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        _stop_process(process)
        process.wait()
        for reader in readers:
            reader.join()
        raise ExternalToolError(
            f"Command timed out after {timeout:g} seconds: {command[0]}"
        ) from error
    for reader in readers:
        reader.join()

    if oversized_streams:
        raise ExternalToolError(
            f"{command[0]} exceeded the {MAXIMUM_CAPTURE_BYTES} byte capture limit on stderr"
        )
    if consumer_errors:
        error = consumer_errors[0]
        if isinstance(error, ExternalToolError):
            raise error
        raise ExternalToolError(f"Cannot process command output: {command[0]}") from error
    if read_errors:
        raise ExternalToolError(f"Cannot read command output: {command[0]}") from read_errors[0]

    stderr_text = _decode_output(stderr)
    if return_code != 0:
        detail = stderr_text.strip() or "no error output"
        detail = sanitize_external_text(detail, limit=MAXIMUM_ERROR_OUTPUT)
        raise ExternalToolError(f"{command[0]} exited with code {return_code}: {detail}")

    return StreamingCommandResult(args=command, stderr=stderr_text)


def _read_stream(
    process: subprocess.Popen[bytes],
    stream: BufferedReader,
    captured: bytearray,
    name: str,
    oversized_streams: list[str],
    read_errors: list[OSError],
    *,
    state_lock: threading.Lock,
) -> None:
    try:
        while chunk := stream.read(READ_CHUNK_BYTES):
            remaining = MAXIMUM_CAPTURE_BYTES - len(captured)
            if remaining > 0:
                captured.extend(chunk[:remaining])
            if len(chunk) > remaining:
                with state_lock:
                    oversized_streams.append(name)
                _stop_process(process)
                return
    except OSError as error:
        with state_lock:
            read_errors.append(error)
        _stop_process(process)
    finally:
        stream.close()


def _consume_stream(
    process: subprocess.Popen[bytes],
    stream: BufferedReader,
    consumer: Callable[[bytes], None],
    consumer_errors: list[Exception],
    *,
    state_lock: threading.Lock,
) -> None:
    try:
        while chunk := stream.read(READ_CHUNK_BYTES):
            consumer(chunk)
    except Exception as error:
        with state_lock:
            consumer_errors.append(error)
        _stop_process(process)
    finally:
        stream.close()


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    try:
        process.kill()
    except OSError:
        pass


def _decode_output(content: bytearray) -> str:
    return content.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
