from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from lingomux.errors import ExternalToolError

MAXIMUM_ERROR_OUTPUT = 2_000


@dataclass(frozen=True, slots=True)
class CommandResult:
    args: tuple[str, ...]
    stdout: str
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
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise ExternalToolError(f"Required command was not found: {command[0]}") from error
    except OSError as error:
        raise ExternalToolError(f"Cannot start command {command[0]}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise ExternalToolError(
            f"Command timed out after {timeout:g} seconds: {command[0]}"
        ) from error

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no error output"
        if len(detail) > MAXIMUM_ERROR_OUTPUT:
            detail = f"{detail[:MAXIMUM_ERROR_OUTPUT]}... [truncated]"
        raise ExternalToolError(f"{command[0]} exited with code {result.returncode}: {detail}")

    return CommandResult(args=command, stdout=result.stdout, stderr=result.stderr)
