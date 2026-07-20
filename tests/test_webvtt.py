from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import SubtitleParseError
from lingomux.paths import promote_outputs
from lingomux.subtitles import (
    SubtitleCue,
    TimedDocument,
    WebVttParseLimits,
    parse_webvtt,
    read_webvtt,
    render_webvtt,
    write_webvtt,
)
from lingomux.subtitles.webvtt import MAXIMUM_WEBVTT_BYTES

SAMPLE = """WEBVTT

intro
00:00:01.000 --> 00:00:02.500
Hello.

00:03,000 --> 00:05,125
Second line
continues here.
"""


def test_parse_webvtt_supports_ids_anonymous_cues_and_multiline_text() -> None:
    document = parse_webvtt(SAMPLE, language="fas")

    assert document.language == "fa"
    assert [cue.id for cue in document.cues] == ["intro", "2"]
    assert document.cues[0].start_us == 1_000_000
    assert document.cues[1].duration_us == 2_125_000
    assert document.cues[1].text == "Second line\ncontinues here."


def test_parse_webvtt_accepts_a_unicode_byte_order_mark() -> None:
    document = parse_webvtt("\ufeffWEBVTT\n\n00:00.000 --> 00:01.000\nText\n")

    assert document.cues[0].text == "Text"


def test_read_webvtt_accepts_a_utf8_byte_order_mark(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.vtt"
    subtitle.write_text(SAMPLE, encoding="utf-8-sig")

    assert read_webvtt(subtitle).cues == parse_webvtt(SAMPLE).cues


def test_webvtt_round_trip_preserves_voice_and_emphasis_tags() -> None:
    content = (
        "WEBVTT\n\nvoice\n00:00:00.000 --> 00:00:01.000\n"
        "<v Narrator><i>Hello</i> <b>there</b></v>\n"
    )

    first = parse_webvtt(content)
    rendered = render_webvtt(first)
    second = parse_webvtt(rendered)

    assert second == first
    assert second.cues[0].text == "<v Narrator><i>Hello</i> <b>there</b></v>"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (
            "WEBVTT\n\nSTYLE\n::cue { color: red; }\n",
            "WebVTT STYLE blocks are not supported",
        ),
        (
            "WEBVTT\n\nREGION\nid:main\n",
            "WebVTT REGION blocks are not supported",
        ),
        (
            "WEBVTT\nRegion: id=main width=40%\n\n",
            "WebVTT REGION blocks are not supported",
        ),
        (
            "WEBVTT\n\nNOTE source note\nThis must not disappear.\n",
            "WebVTT NOTE blocks are not supported",
        ),
    ],
)
def test_parse_webvtt_rejects_unsupported_blocks(content: str, message: str) -> None:
    with pytest.raises(SubtitleParseError) as error:
        parse_webvtt(content)

    assert str(error.value) == message


def test_parse_webvtt_rejects_cue_settings() -> None:
    content = "WEBVTT\n\n00:00.000 --> 00:01.000 align:start\nText\n"

    with pytest.raises(SubtitleParseError) as error:
        parse_webvtt(content)

    assert str(error.value) == "Cue block 1 uses unsupported WebVTT settings"


@pytest.mark.parametrize(
    "text",
    [
        "<c.warning>Text</c>",
        "<ruby>Text</ruby>",
        "<00:00:00.500>Text",
        "Text < broken",
    ],
)
def test_parse_webvtt_rejects_unsupported_inline_tags(text: str) -> None:
    content = f"WEBVTT\n\n00:00.000 --> 00:01.000\n{text}\n"

    with pytest.raises(SubtitleParseError, match="unsupported WebVTT inline tag"):
        parse_webvtt(content)


def test_parse_webvtt_rejects_unbalanced_inline_tags() -> None:
    content = "WEBVTT\n\n00:00.000 --> 00:01.000\n<i>Text</b>\n"

    with pytest.raises(SubtitleParseError, match="unbalanced WebVTT inline tags"):
        parse_webvtt(content)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "WebVTT signature is missing"),
        ("WEBVTT title\n", "WebVTT header metadata is not supported"),
        (
            "WEBVTT\n00:00.000 --> 00:01.000\nText\n",
            "WebVTT header must end with a blank line",
        ),
    ],
)
def test_parse_webvtt_rejects_invalid_headers(content: str, message: str) -> None:
    with pytest.raises(SubtitleParseError) as error:
        parse_webvtt(content)

    assert str(error.value) == message


def test_parse_webvtt_rejects_duplicate_explicit_ids() -> None:
    content = (
        "WEBVTT\n\nsame\n00:00.000 --> 00:01.000\nFirst\n\nsame\n00:01.000 --> 00:02.000\nSecond\n"
    )

    with pytest.raises(SubtitleParseError, match="cue IDs must be unique"):
        parse_webvtt(content)


def test_anonymous_id_does_not_collide_with_an_explicit_id() -> None:
    content = "WEBVTT\n\n00:00.000 --> 00:01.000\nFirst\n\n1\n00:01.000 --> 00:02.000\nSecond\n"

    document = parse_webvtt(content)

    assert [cue.id for cue in document.cues] == ["vtt-1", "1"]


def test_anonymous_id_uses_a_suffix_after_two_collisions() -> None:
    content = (
        "WEBVTT\n\n00:00.000 --> 00:01.000\nFirst\n\n"
        "1\n00:01.000 --> 00:02.000\nSecond\n\n"
        "vtt-1\n00:02.000 --> 00:03.000\nThird\n"
    )

    document = parse_webvtt(content)

    assert [cue.id for cue in document.cues] == ["vtt-1-2", "1", "vtt-1"]


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (
            WebVttParseLimits(maximum_input_characters=len(SAMPLE) - 1),
            "character input limit",
        ),
        (WebVttParseLimits(maximum_cues=1), "1 cue limit"),
        (WebVttParseLimits(maximum_cue_text_characters=5), "character text limit"),
        (WebVttParseLimits(maximum_line_characters=10), "character line limit"),
    ],
)
def test_parse_webvtt_enforces_parser_limits(
    limits: WebVttParseLimits,
    message: str,
) -> None:
    with pytest.raises(SubtitleParseError, match=message):
        parse_webvtt(SAMPLE, limits=limits)


def test_webvtt_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="limits must be positive"):
        WebVttParseLimits(maximum_cues=0)


def test_parse_webvtt_rejects_invalid_timestamp_components() -> None:
    content = "WEBVTT\n\n00:60.000 --> 00:61.000\nText\n"

    with pytest.raises(SubtitleParseError, match="Invalid WebVTT timestamp"):
        parse_webvtt(content)


def test_parse_webvtt_rejects_a_nonpositive_interval() -> None:
    content = "WEBVTT\n\n00:02.000 --> 00:01.000\nText\n"

    with pytest.raises(SubtitleParseError, match="invalid time interval"):
        parse_webvtt(content)


def test_render_webvtt_rejects_submillisecond_timestamps() -> None:
    document = TimedDocument(
        cues=[SubtitleCue(id="1", start_us=500, end_us=1_000_000, text="Text")]
    )

    with pytest.raises(SubtitleParseError, match="millisecond precision"):
        render_webvtt(document)


def test_render_webvtt_rejects_an_invalid_id() -> None:
    document = TimedDocument(
        cues=[SubtitleCue(id="bad --> id", start_us=0, end_us=1_000_000, text="Text")]
    )

    with pytest.raises(SubtitleParseError, match="invalid WebVTT ID"):
        render_webvtt(document)


def test_render_webvtt_rejects_unsupported_inline_tags() -> None:
    document = TimedDocument(
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="<c.red>Text</c>")]
    )

    with pytest.raises(SubtitleParseError, match="unsupported WebVTT inline tag"):
        render_webvtt(document)


def test_render_webvtt_supports_an_empty_document() -> None:
    assert render_webvtt(TimedDocument()) == "WEBVTT\n\n"


def test_write_webvtt_round_trips_without_a_byte_order_mark(tmp_path: Path) -> None:
    document = parse_webvtt(SAMPLE)
    output = write_webvtt(document, tmp_path / "sample.vtt")

    assert not output.read_bytes().startswith(b"\xef\xbb\xbf")
    assert read_webvtt(output) == document


def test_write_webvtt_overwrites_an_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "sample.vtt"
    output.write_text("old content", encoding="utf-8")

    write_webvtt(parse_webvtt(SAMPLE), output, overwrite=True)

    assert read_webvtt(output) == parse_webvtt(SAMPLE)
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def test_write_webvtt_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    document = parse_webvtt(SAMPLE)
    output = tmp_path / "sample.vtt"

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.subtitles.webvtt.promote_outputs", race_before_promotion)

    with pytest.raises(SubtitleParseError, match="appeared while the job was running"):
        write_webvtt(document, output)

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_write_webvtt_requires_vtt_extension(tmp_path: Path) -> None:
    with pytest.raises(SubtitleParseError, match=r"\.vtt extension"):
        write_webvtt(parse_webvtt(SAMPLE), tmp_path / "sample.srt")


def test_read_webvtt_rejects_an_oversized_file(tmp_path: Path) -> None:
    subtitle = tmp_path / "oversized.vtt"
    with subtitle.open("wb") as output:
        output.truncate(MAXIMUM_WEBVTT_BYTES + 1)

    with pytest.raises(SubtitleParseError, match="20 MB input limit"):
        read_webvtt(subtitle)


def test_read_webvtt_rejects_invalid_utf8(tmp_path: Path) -> None:
    subtitle = tmp_path / "invalid.vtt"
    subtitle.write_bytes(b"WEBVTT\n\n\xff")

    with pytest.raises(SubtitleParseError, match="not valid UTF-8"):
        read_webvtt(subtitle)


def test_read_webvtt_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SubtitleParseError, match="Cannot read WebVTT subtitle"):
        read_webvtt(tmp_path / "missing.vtt")
