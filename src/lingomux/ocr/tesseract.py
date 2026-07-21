from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.process import CommandResult, find_executable, run_command


class CommandRunner(Protocol):
    def __call__(
        self,
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult: ...


class TesseractInstallation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    executable: Path
    version: str = Field(min_length=1, max_length=500)
    languages: tuple[str, ...]

    def require_language(self, language: str) -> None:
        requested = language.casefold()
        if requested not in {item.casefold() for item in self.languages}:
            raise InvalidInputError(
                f"Tesseract language data is not installed: {language}; "
                f"available: {', '.join(self.languages) or 'none'}"
            )


def inspect_tesseract(
    executable: Path | None = None,
    *,
    runner: CommandRunner = run_command,
) -> TesseractInstallation:
    resolved = executable or find_executable("tesseract")
    if resolved is None:
        raise ExternalToolError("Tesseract was not found; install it or pass --tesseract")
    version_result = runner((resolved, "--version"), timeout=10)
    version = next(
        (line.strip() for line in version_result.stdout.splitlines() if line.strip()),
        "",
    )
    if not version:
        raise ExternalToolError("Tesseract returned no version information")
    language_result = runner((resolved, "--list-langs"), timeout=30)
    languages = tuple(
        sorted(
            {
                line.strip()
                for line in language_result.stdout.splitlines()
                if line.strip() and not line.casefold().startswith("list of available languages")
            },
            key=str.casefold,
        )
    )
    return TesseractInstallation(
        executable=resolved,
        version=version,
        languages=languages,
    )
