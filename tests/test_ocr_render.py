from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.ocr import build_bitmap_packet_probe_command, build_bitmap_render_command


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
