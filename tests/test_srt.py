from pathlib import Path

import pytest

from lingomux.errors import SubtitleParseError
from lingomux.subtitles import parse_srt, read_srt, render_srt, write_srt

SAMPLE = """1
00:00:01,000 --> 00:00:02,500
Hello.

scene-2
00:00:03.000 --> 00:00:05.125
Second line
continues here.
"""


def test_parse_and_render_srt() -> None:
    document = parse_srt(SAMPLE, language="fas")

    assert document.language == "fa"
    assert document.cues[0].start_us == 1_000_000
    assert document.cues[1].duration_us == 2_125_000
    assert document.duration_us == 5_125_000
    assert "00:00:03,000 --> 00:00:05,125" in render_srt(document)


def test_reject_duplicate_cue_ids() -> None:
    content = SAMPLE.replace("scene-2", "1")

    with pytest.raises(SubtitleParseError, match="unique"):
        parse_srt(content)


def test_reject_invalid_interval() -> None:
    content = SAMPLE.replace("00:00:02,500", "00:00:00,500")

    with pytest.raises(SubtitleParseError, match="invalid time interval"):
        parse_srt(content)


def test_write_srt_is_explicit_about_overwrite(tmp_path: Path) -> None:
    document = parse_srt(SAMPLE)
    output = tmp_path / "sample.srt"

    write_srt(document, output)
    assert read_srt(output).cues == document.cues

    with pytest.raises(SubtitleParseError, match="already exists"):
        write_srt(document, output)


def test_write_srt_requires_srt_extension(tmp_path: Path) -> None:
    document = parse_srt(SAMPLE)

    with pytest.raises(SubtitleParseError, match=r"\.srt extension"):
        write_srt(document, tmp_path / "movie.mkv")


def test_write_srt_does_not_replace_an_input(tmp_path: Path) -> None:
    document = parse_srt(SAMPLE)
    source = tmp_path / "source.srt"
    source.write_text(SAMPLE, encoding="utf-8")

    with pytest.raises(SubtitleParseError, match="cannot replace an input"):
        write_srt(document, source, overwrite=True, inputs=(source,))

    assert source.read_text(encoding="utf-8") == SAMPLE
