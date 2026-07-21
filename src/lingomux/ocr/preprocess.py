from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import InvalidInputError


class OcrPreprocessSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scale: int = Field(default=2, ge=1, le=4)
    contrast: float = Field(default=1.4, ge=0.5, le=3, allow_inf_nan=False)
    brightness: float = Field(default=0.02, ge=-1, le=1, allow_inf_nan=False)
    sharpen: float = Field(default=0.8, ge=0, le=5, allow_inf_nan=False)
    grayscale: bool = True


def build_ocr_preprocess_command(
    source: Path,
    output: Path,
    *,
    settings: OcrPreprocessSettings,
    ffmpeg: Path = Path("ffmpeg"),
) -> tuple[str, ...]:
    if source.resolve() == output.resolve():
        raise InvalidInputError("OCR preprocessing output cannot replace its input")
    filters: list[str] = []
    if settings.grayscale:
        filters.append("format=gray")
    if settings.scale != 1:
        filters.append(f"scale=iw*{settings.scale}:ih*{settings.scale}:flags=lanczos")
    filters.append(f"eq=contrast={settings.contrast:g}:brightness={settings.brightness:g}")
    if settings.sharpen > 0:
        filters.append(f"unsharp=5:5:{settings.sharpen:g}:5:5:0")
    return (
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vf",
        ",".join(filters),
        "-frames:v",
        "1",
        str(output),
    )
