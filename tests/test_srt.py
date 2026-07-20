import random
from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest import MonkeyPatch

from lingomux.errors import SubtitleParseError
from lingomux.paths import promote_outputs
from lingomux.subtitles import (
    SrtParseLimits,
    SubtitleCue,
    TimedDocument,
    parse_srt,
    read_srt,
    render_srt,
    write_srt,
)
from lingomux.subtitles.srt import MAXIMUM_SRT_BYTES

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


def test_write_srt_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    document = parse_srt(SAMPLE)
    output = tmp_path / "sample.srt"

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.subtitles.srt.promote_outputs", race_before_promotion)

    with pytest.raises(SubtitleParseError, match="appeared while the job was running"):
        write_srt(document, output)

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_write_srt_overwrite_replaces_an_existing_output(tmp_path: Path) -> None:
    document = parse_srt(SAMPLE)
    output = tmp_path / "sample.srt"
    output.write_text("old subtitle", encoding="utf-8")

    write_srt(document, output, overwrite=True)

    assert read_srt(output).cues == document.cues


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


@pytest.mark.parametrize("cue_id", [" first", "first\nsecond", "first\rsecond"])
def test_reject_srt_unsafe_cue_ids(cue_id: str) -> None:
    with pytest.raises(ValidationError, match="single trimmed line"):
        SubtitleCue(id=cue_id, start_us=0, end_us=1_000_000, text="Hello")


@pytest.mark.parametrize("text", ["First\n\nSecond", "First\n \nSecond", "First\rSecond"])
def test_reject_srt_unsafe_cue_text(text: str) -> None:
    with pytest.raises(ValidationError, match="unsafe control"):
        SubtitleCue(id="1", start_us=0, end_us=1_000_000, text=text)


def test_render_rejects_submillisecond_timestamps() -> None:
    document = TimedDocument(
        cues=[SubtitleCue(id="1", start_us=500, end_us=1_000_000, text="Hello")]
    )

    with pytest.raises(SubtitleParseError, match="millisecond precision"):
        render_srt(document)


def test_render_rejects_timestamps_at_1000_hours() -> None:
    document = TimedDocument(
        cues=[
            SubtitleCue(
                id="1",
                start_us=3_599_999_000_000,
                end_us=3_600_000_000_000,
                text="Hello",
            )
        ]
    )

    with pytest.raises(SubtitleParseError, match="1000 hours"):
        render_srt(document)


def test_read_srt_rejects_an_oversized_file(tmp_path: Path) -> None:
    subtitle = tmp_path / "oversized.srt"
    with subtitle.open("wb") as output:
        output.truncate(MAXIMUM_SRT_BYTES + 1)

    with pytest.raises(SubtitleParseError, match="20 MB input limit"):
        read_srt(subtitle)


def test_parse_srt_enforces_the_input_character_boundary() -> None:
    parse_srt(SAMPLE, limits=SrtParseLimits(maximum_input_characters=len(SAMPLE)))

    with pytest.raises(SubtitleParseError) as error:
        parse_srt(SAMPLE, limits=SrtParseLimits(maximum_input_characters=len(SAMPLE) - 1))
    assert str(error.value) == (f"Subtitle exceeds the {len(SAMPLE) - 1} character input limit")


def test_parse_srt_enforces_the_cue_count_boundary() -> None:
    document = parse_srt(SAMPLE, limits=SrtParseLimits(maximum_cues=2))

    assert len(document.cues) == 2
    with pytest.raises(SubtitleParseError) as error:
        parse_srt(SAMPLE, limits=SrtParseLimits(maximum_cues=1))
    assert str(error.value) == "Subtitle exceeds the 1 cue limit"


def test_parse_srt_enforces_the_cue_text_boundary() -> None:
    content = "1\n00:00:00,000 --> 00:00:01,000\nFirst line\nSecond line\n"
    text_length = len("First line\nSecond line")
    parse_srt(content, limits=SrtParseLimits(maximum_cue_text_characters=text_length))

    with pytest.raises(SubtitleParseError) as error:
        parse_srt(
            content,
            limits=SrtParseLimits(maximum_cue_text_characters=text_length - 1),
        )
    assert str(error.value) == f"Cue 1 exceeds the {text_length - 1} character text limit"


def test_parse_srt_enforces_the_line_length_boundary() -> None:
    text = "x" * 40
    content = f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n"
    parse_srt(content, limits=SrtParseLimits(maximum_line_characters=40))

    with pytest.raises(SubtitleParseError) as error:
        parse_srt(content, limits=SrtParseLimits(maximum_line_characters=39))
    assert str(error.value) == "Subtitle line 3 exceeds the 39 character line limit"


def test_parse_srt_checks_line_length_before_trimming() -> None:
    content = " " * 41

    with pytest.raises(SubtitleParseError) as error:
        parse_srt(content, limits=SrtParseLimits(maximum_line_characters=40))
    assert str(error.value) == "Subtitle line 1 exceeds the 40 character line limit"


def test_read_srt_accepts_custom_parse_limits(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.srt"
    subtitle.write_text(SAMPLE, encoding="utf-8")

    with pytest.raises(SubtitleParseError, match="1 cue limit"):
        read_srt(subtitle, limits=SrtParseLimits(maximum_cues=1))


def test_parse_srt_rejects_nonpositive_limits() -> None:
    with pytest.raises(ValueError, match="limits must be positive"):
        SrtParseLimits(maximum_cues=0)


def test_seeded_random_invalid_timestamps_remain_bounded() -> None:
    generator = random.Random(20_260_720)
    limits = SrtParseLimits(
        maximum_input_characters=512,
        maximum_cues=4,
        maximum_cue_text_characters=128,
        maximum_line_characters=128,
    )
    for cue_number in range(64):
        invalid_minute = generator.randint(60, 99)
        invalid_second = generator.randint(60, 99)
        text = "".join(generator.choice("abc XYZ 012") for _ in range(32)).strip() or "Text"
        content = (
            f"{cue_number}\n00:{invalid_minute:02d}:00,000 --> "
            f"00:00:{invalid_second:02d},500\n{text}\n"
        )
        with pytest.raises(SubtitleParseError, match="Invalid SRT timestamp"):
            parse_srt(content, limits=limits)


def test_parse_srt_accepts_spaces_on_blank_separator_lines() -> None:
    document = parse_srt(
        "1\n00:00:00,000 --> 00:00:01,000\nFirst\n   \n2\n00:00:02,000 --> 00:00:03,000\nSecond\n"
    )

    assert [cue.text for cue in document.cues] == ["First", "Second"]


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\v", "\f", "\x85", "\0"])
def test_cue_ids_reject_unsafe_separators(separator: str) -> None:
    with pytest.raises(ValidationError, match="single trimmed line"):
        SubtitleCue(id=f"one{separator}two", start_us=0, end_us=1_000, text="Text")


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\v", "\f", "\x85", "\0"])
def test_cue_text_rejects_unsafe_separators(separator: str) -> None:
    with pytest.raises(ValidationError, match="unsafe control"):
        SubtitleCue(id="1", start_us=0, end_us=1_000, text=f"one{separator}two")
