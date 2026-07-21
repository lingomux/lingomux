from __future__ import annotations

from pathlib import Path

from lingomux.errors import InvalidInputError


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
