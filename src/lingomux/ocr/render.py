from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.ocr.models import BitmapCueImage
from lingomux.ocr.packets import parse_bitmap_packet_timing
from lingomux.ocr.png import read_png_dimensions
from lingomux.process import CommandResult, run_command

MAXIMUM_PACKET_JSON_CHARACTERS = 10_000_000


class CommandRunner(Protocol):
    def __call__(
        self,
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult: ...


def build_bitmap_packet_probe_command(
    media: Path,
    *,
    stream_index: int,
    ffprobe: Path = Path("ffprobe"),
) -> tuple[str, ...]:
    if stream_index < 0:
        raise InvalidInputError("Bitmap subtitle stream index cannot be negative")
    return (
        str(ffprobe),
        "-v",
        "error",
        "-select_streams",
        str(stream_index),
        "-show_packets",
        "-show_entries",
        "packet=pts_time,duration_time",
        "-of",
        "json",
        str(media),
    )


def build_bitmap_render_command(
    media: Path,
    output_pattern: Path,
    *,
    stream_index: int,
    ffmpeg: Path = Path("ffmpeg"),
) -> tuple[str, ...]:
    if stream_index < 0:
        raise InvalidInputError("Bitmap subtitle stream index cannot be negative")
    if "%" not in output_pattern.name or output_pattern.suffix.casefold() != ".png":
        raise InvalidInputError("Bitmap render output must be a numbered PNG pattern")
    return (
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(media),
        "-filter_complex",
        f"[0:{stream_index}]null[bitmap]",
        "-map",
        "[bitmap]",
        "-fps_mode",
        "passthrough",
        "-frame_pts",
        "1",
        str(output_pattern),
    )


def render_bitmap_cues(
    media: Path,
    output_directory: Path,
    *,
    stream_index: int,
    maximum_images: int = 100_000,
    ffmpeg: Path = Path("ffmpeg"),
    ffprobe: Path = Path("ffprobe"),
    runner: CommandRunner = run_command,
) -> tuple[BitmapCueImage, ...]:
    if not media.is_file():
        raise InvalidInputError(f"Media file does not exist: {media}")
    if maximum_images <= 0:
        raise InvalidInputError("Maximum bitmap image count must be positive")
    if output_directory.exists() and any(output_directory.iterdir()):
        raise InvalidInputError("Bitmap render directory must be empty")
    output_directory.mkdir(parents=True, exist_ok=True)
    probe = runner(
        build_bitmap_packet_probe_command(
            media,
            stream_index=stream_index,
            ffprobe=ffprobe,
        ),
        timeout=120,
    )
    if len(probe.stdout) > MAXIMUM_PACKET_JSON_CHARACTERS:
        raise ExternalToolError("FFprobe bitmap packet data exceeds the parser limit")
    try:
        packet_payload = json.loads(probe.stdout)
    except json.JSONDecodeError as error:
        raise ExternalToolError("FFprobe returned invalid bitmap packet JSON") from error
    timings = parse_bitmap_packet_timing(packet_payload)
    if len(timings) > maximum_images:
        raise ExternalToolError(f"Bitmap subtitle stream exceeds {maximum_images} images")
    pattern = output_directory / "cue-%012d.png"
    runner(
        build_bitmap_render_command(
            media,
            pattern,
            stream_index=stream_index,
            ffmpeg=ffmpeg,
        ),
        timeout=None,
    )
    images = tuple(sorted(output_directory.glob("cue-*.png")))
    if len(images) != len(timings):
        raise ExternalToolError(
            f"Rendered bitmap count {len(images)} does not match packet count {len(timings)}"
        )
    cues: list[BitmapCueImage] = []
    for timing, image in zip(timings, images, strict=True):
        width, height = read_png_dimensions(image)
        cues.append(
            BitmapCueImage(
                path=image,
                start_us=timing.start_us,
                end_us=timing.end_us,
                stream_index=stream_index,
                width=width,
                height=height,
            )
        )
    return tuple(cues)
