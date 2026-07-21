from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.ocr import TesseractInstallation, inspect_tesseract, recognize_subtitle_image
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


def test_recognize_subtitle_image_requests_tsv(tmp_path: Path) -> None:
    image = tmp_path / "cue.png"
    image.write_bytes(b"fixture")
    installation = TesseractInstallation(
        executable=Path("tesseract"),
        version="tesseract 5.5.2",
        languages=("fas",),
    )

    def runner(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        assert command[-1] == "tsv"
        assert command[command.index("-l") + 1] == "fas"
        return CommandResult(
            args=command,
            stdout=(
                "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tconf\ttext\n"
                "5\t1\t1\t1\t1\t1\t95\tسلام\n"
            ),
            stderr="",
        )

    result = recognize_subtitle_image(
        image,
        installation=installation,
        language="fas",
        runner=runner,
    )

    assert result.text == "سلام"
    assert result.confidence == 0.95
