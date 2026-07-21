from pathlib import Path

import pytest

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.ocr import (
    OcrPreprocessSettings,
    build_ocr_preprocess_command,
    preprocess_ocr_image,
)


def test_ocr_preprocess_command_scales_and_sharpens() -> None:
    command = build_ocr_preprocess_command(
        Path("cue.png"),
        Path("cue.prepared.png"),
        settings=OcrPreprocessSettings(scale=3, contrast=1.5, brightness=0.1),
    )

    filters = command[command.index("-vf") + 1]
    assert "format=gray" in filters
    assert "scale=iw*3:ih*3:flags=lanczos" in filters
    assert "eq=contrast=1.5:brightness=0.1" in filters


def test_ocr_preprocess_rejects_in_place_output() -> None:
    with pytest.raises(InvalidInputError, match="cannot replace"):
        build_ocr_preprocess_command(
            Path("cue.png"),
            Path("cue.png"),
            settings=OcrPreprocessSettings(),
        )


def test_preprocess_ocr_image_runs_ffmpeg(tmp_path: Path) -> None:
    source = tmp_path / "cue.png"
    output = tmp_path / "prepared.png"
    source.write_bytes(b"not a real png")

    ffmpeg = Path("missing-ffmpeg")
    with pytest.raises(ExternalToolError, match="missing-ffmpeg"):
        preprocess_ocr_image(source, output, ffmpeg=ffmpeg)

    assert not output.exists()
