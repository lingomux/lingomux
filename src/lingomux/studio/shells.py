from __future__ import annotations

import re
import shlex
from collections.abc import Sequence

from lingomux.errors import InvalidInputError
from lingomux.studio.models import ShellKind

POWERSHELL_SAFE = re.compile(r"^[A-Za-z0-9_./:\\-]+$")
CMD_EXPANSION = re.compile(r"([%!])")


def render_shell_command(
    arguments: Sequence[str],
    *,
    shell: ShellKind,
    executable: str = "lingomux",
) -> str:
    values = (executable, *arguments)
    for value in values:
        if "\x00" in value or "\r" in value or "\n" in value:
            raise InvalidInputError("Command arguments contain blocked characters")
    if shell is ShellKind.POSIX:
        return shlex.join(values)
    if shell is ShellKind.CMD:
        return " ".join(_quote_cmd(value) for value in values)
    return " ".join(_quote_powershell(value) for value in values)


def _quote_powershell(value: str) -> str:
    if value and POWERSHELL_SAFE.fullmatch(value):
        return value
    return "'" + value.replace("'", "''") + "'"


def _quote_cmd(value: str) -> str:
    pieces = CMD_EXPANSION.split(value)
    return "".join(
        f"^{piece}" if piece in {"%", "!"} else _quote_cmd_segment(piece) for piece in pieces
    )


def _quote_cmd_segment(value: str) -> str:
    result = ['"']
    backslashes = 0
    for character in value:
        if character == "\\":
            backslashes += 1
            continue
        if character == '"':
            result.append("\\" * (backslashes * 2 + 1))
            result.append('"')
        else:
            result.append("\\" * backslashes)
            result.append(character)
        backslashes = 0
    result.append("\\" * (backslashes * 2))
    result.append('"')
    return "".join(result)
