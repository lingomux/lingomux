from pathlib import Path

import pytest

from lingomux.errors import ExternalToolError
from lingomux.ocr import read_png_dimensions


def png_header(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
    )


def test_read_png_dimensions_reads_ihdr(tmp_path: Path) -> None:
    image = tmp_path / "cue.png"
    image.write_bytes(png_header(1920, 1080))

    assert read_png_dimensions(image) == (1920, 1080)


def test_read_png_dimensions_rejects_invalid_signature(tmp_path: Path) -> None:
    image = tmp_path / "cue.png"
    image.write_bytes(b"not a png")

    with pytest.raises(ExternalToolError, match="valid PNG"):
        read_png_dimensions(image)
