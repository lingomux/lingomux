from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.ocr import (
    build_bitmap_packet_probe_command,
    build_bitmap_render_command,
    render_bitmap_cues,
)
from lingomux.process import CommandResult


def test_bitmap_packet_probe_uses_absolute_stream_index() -> None:
    command = build_bitmap_packet_probe_command(Path("film.mkv"), stream_index=4)

    assert command[command.index("-select_streams") + 1] == "4"
    assert "packet=pts_time,duration_time" in command


def test_bitmap_render_uses_subtitle_filter_input() -> None:
    command = build_bitmap_render_command(
        Path("film.mkv"),
        Path("cue-%012d.png"),
        stream_index=4,
    )

    assert command[command.index("-filter_complex") + 1] == "[0:4]null[bitmap]"
    assert command[command.index("-fps_mode") + 1] == "passthrough"
    assert command[-1] == "cue-%012d.png"


def test_bitmap_render_requires_numbered_png_pattern() -> None:
    with pytest.raises(InvalidInputError, match="numbered PNG"):
        build_bitmap_render_command(Path("film.mkv"), Path("cue.png"), stream_index=4)


def test_render_bitmap_cues_pairs_images_with_packets(tmp_path: Path) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "frames"
    png_header = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (1920).to_bytes(4, "big")
        + (1080).to_bytes(4, "big")
    )

    def runner(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        if command[0].endswith("ffprobe"):
            return CommandResult(
                args=command,
                stdout=(
                    '{"packets":[{"pts_time":"1.0","duration_time":"1.0"},'
                    '{"pts_time":"3.0","duration_time":"1.5"}]}'
                ),
                stderr="",
            )
        (output / "cue-000000000001.png").write_bytes(png_header)
        (output / "cue-000000000002.png").write_bytes(png_header)
        return CommandResult(args=command, stdout="", stderr="")

    cues = render_bitmap_cues(media, output, stream_index=4, runner=runner)

    assert [(cue.start_us, cue.end_us) for cue in cues] == [
        (1_000_000, 2_000_000),
        (3_000_000, 4_500_000),
    ]
    assert cues[0].width == 1920
