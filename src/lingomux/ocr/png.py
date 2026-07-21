from __future__ import annotations

from pathlib import Path

from lingomux.errors import ExternalToolError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAXIMUM_IMAGE_DIMENSION = 32_768


def read_png_dimensions(path: Path) -> tuple[int, int]:
    try:
        with path.open("rb") as source:
            header = source.read(24)
    except OSError as error:
        raise ExternalToolError(f"Cannot read OCR image: {path}") from error
    if len(header) != 24 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
        raise ExternalToolError(f"OCR image is not a valid PNG: {path}")
    width = int.from_bytes(header[16:20], byteorder="big")
    height = int.from_bytes(header[20:24], byteorder="big")
    if not 0 < width <= MAXIMUM_IMAGE_DIMENSION or not 0 < height <= MAXIMUM_IMAGE_DIMENSION:
        raise ExternalToolError(f"OCR PNG dimensions are outside the allowed range: {path}")
    return width, height
