from __future__ import annotations

from pydantic import BaseModel

from lingomux.errors import ExternalToolError
from lingomux.process import find_executable, run_command


class ToolStatus(BaseModel):
    name: str
    required: bool
    available: bool
    path: str | None = None
    version: str | None = None


TOOLS: tuple[tuple[str, bool, str], ...] = (
    ("ffmpeg", True, "-version"),
    ("ffprobe", True, "-version"),
    ("mkvmerge", False, "--version"),
    ("whisper", False, "--help"),
)


def collect_tool_status() -> list[ToolStatus]:
    statuses: list[ToolStatus] = []
    for name, required, version_option in TOOLS:
        executable = find_executable(name)
        if executable is None:
            statuses.append(ToolStatus(name=name, required=required, available=False))
            continue

        try:
            version_result = run_command((executable, version_option), timeout=10)
        except ExternalToolError:
            if required:
                raise
            statuses.append(
                ToolStatus(name=name, required=required, available=True, path=str(executable))
            )
            continue
        first_line = version_result.stdout.splitlines()[0] if version_result.stdout else None
        statuses.append(
            ToolStatus(
                name=name,
                required=required,
                available=True,
                path=str(executable),
                version=first_line,
            )
        )
    return statuses
