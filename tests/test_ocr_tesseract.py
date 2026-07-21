from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.ocr import inspect_tesseract
from lingomux.process import CommandResult


def test_inspect_tesseract_reads_version_and_languages() -> None:
    def runner(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        stdout = (
            "tesseract 5.5.2\n"
            if "--version" in command
            else "List of available languages in tessdata (2):\neng\nfas\n"
        )
        return CommandResult(args=command, stdout=stdout, stderr="")

    installation = inspect_tesseract(Path("tesseract"), runner=runner)

    assert installation.version == "tesseract 5.5.2"
    assert installation.languages == ("eng", "fas")
    installation.require_language("fas")


def test_tesseract_installation_rejects_missing_language() -> None:
    def runner(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        stdout = "tesseract 5.5.2\n" if "--version" in command else "eng\n"
        return CommandResult(args=command, stdout=stdout, stderr="")

    installation = inspect_tesseract(Path("tesseract"), runner=runner)

    with pytest.raises(InvalidInputError, match="fas"):
        installation.require_language("fas")
