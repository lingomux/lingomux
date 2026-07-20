from pathlib import Path

import pytest

from lingomux.errors import SubtitleParseError
from lingomux.subtitles import AssParseLimits, parse_ass, read_ass, render_ass
from lingomux.subtitles.ass import MAXIMUM_ASS_BYTES

ASS_SAMPLE = r"""[Script Info]
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,,First line\NSecond, part
Dialogue: 0,0:00:03.00,0:00:04.75,Default,,0,0,0,,{\i1}Italic{\i0} and {\b1}bold{\b0}
"""

SSA_SAMPLE = """[Script Info]
ScriptType: v4.00

[Events]
Format: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: Marked=0,0:00:00.10,0:00:01.20,Default,,0,0,0,,SSA text
"""


def test_parse_ass_reads_plain_dialogue_and_safe_emphasis() -> None:
    document = parse_ass(ASS_SAMPLE, language="fas")

    assert document.language == "fa"
    assert document.cues[0].start_us == 1_250_000
    assert document.cues[0].text == "First line\nSecond, part"
    assert document.cues[1].text == "<i>Italic</i> and <b>bold</b>"
    assert r"{\i1}Italic{\i0}" in render_ass(document)


def test_parse_ass_reads_the_safe_ssa_event_map() -> None:
    document = parse_ass(SSA_SAMPLE)

    assert document.cues[0].start_us == 100_000
    assert document.cues[0].duration_us == 1_100_000


def test_parse_ass_accepts_a_unicode_byte_order_mark() -> None:
    assert parse_ass("\ufeff" + ASS_SAMPLE).cues == parse_ass(ASS_SAMPLE).cues


def test_read_ass_accepts_a_utf8_byte_order_mark(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.ass"
    subtitle.write_text(ASS_SAMPLE, encoding="utf-8-sig")

    assert read_ass(subtitle).cues == parse_ass(ASS_SAMPLE).cues


@pytest.mark.parametrize(
    ("replacement", "message"),
    [
        (
            "[V4+ Styles]\nFormat: Name, Fontname\nStyle: Default,Arial\n\n[Events]",
            "ASS style sections cannot be represented by TimedDocument",
        ),
        ("[Fonts]\nfontname: test\n\n[Events]", "ASS section [Fonts] is not supported"),
        ("; source comment\n[Events]", "ASS comments are not supported"),
        (
            "WrapStyle: 0\n\n[Events]",
            "ASS Script Info field WrapStyle cannot be represented by TimedDocument",
        ),
    ],
)
def test_parse_ass_rejects_content_that_cannot_be_preserved(
    replacement: str,
    message: str,
) -> None:
    content = ASS_SAMPLE.replace("[Events]", replacement, 1)

    with pytest.raises(SubtitleParseError) as error:
        parse_ass(content)

    assert str(error.value) == message


def test_parse_ass_rejects_rendered_style_sections() -> None:
    rendered = render_ass(parse_ass(ASS_SAMPLE))

    with pytest.raises(SubtitleParseError, match="cannot be represented by TimedDocument"):
        parse_ass(rendered)


def test_parse_ass_rejects_an_alternate_format_map() -> None:
    content = ASS_SAMPLE.replace(
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        "Format: Start, End, Text",
    )

    with pytest.raises(SubtitleParseError, match="Format map is not supported"):
        parse_ass(content)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("orphan line\n" + ASS_SAMPLE, "appears outside a section"),
        (
            ASS_SAMPLE.replace("[Events]", "[Script Info]", 1),
            "appears more than once",
        ),
        (
            ASS_SAMPLE.replace(
                "Format: Layer", "Dialogue: 0,0:00:00.00,0:00:01.00\nFormat: Layer", 1
            ),
            "requires a Format line before events",
        ),
        (
            ASS_SAMPLE.replace(
                "Dialogue: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,,First line\\NSecond, part",
                "Dialogue: 0,0:00:01.25",
            ),
            "has too few fields",
        ),
    ],
)
def test_parse_ass_rejects_malformed_structure(content: str, message: str) -> None:
    with pytest.raises(SubtitleParseError, match=message):
        parse_ass(content)


@pytest.mark.parametrize(
    ("dialogue", "message"),
    [
        (
            "Comment: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,,Text",
            "event type Comment is not supported",
        ),
        (
            "Dialogue: 1,0:00:01.25,0:00:02.50,Default,,0,0,0,,Text",
            "uses an unsupported layer",
        ),
        (
            "Dialogue: 0,0:00:01.25,0:00:02.50,Sign,,0,0,0,,Text",
            "uses an unsupported style",
        ),
        (
            "Dialogue: 0,0:00:01.25,0:00:02.50,Default,Actor,0,0,0,,Text",
            "uses an unsupported speaker",
        ),
        (
            "Dialogue: 0,0:00:01.25,0:00:02.50,Default,,20,0,0,,Text",
            "uses unsupported margins",
        ),
        (
            "Dialogue: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,scroll up,Text",
            "uses an unsupported effect",
        ),
    ],
)
def test_parse_ass_rejects_unsupported_event_semantics(dialogue: str, message: str) -> None:
    first_dialogue = ASS_SAMPLE.splitlines()[5]
    content = ASS_SAMPLE.replace(first_dialogue, dialogue, 1)

    with pytest.raises(SubtitleParseError, match=message):
        parse_ass(content)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (r"{\pos(10,20)}Placed", "uses an unsupported override"),
        (r"{\i1", "has an unterminated override"),
        (r"{\i1}Open", "has unbalanced style overrides"),
        (r"{\i0}Close", "has unbalanced style overrides"),
        (r"{\i1}{\b1}Cross{\i0}{\b0}", "has unbalanced style overrides"),
        (r"Soft\nline", "uses an unsupported escape"),
        ("Trailing\\", "has an incomplete escape"),
        ("<i>literal</i>", "contains unsupported angle brackets"),
        ("Stray } brace", "has an unmatched closing brace"),
    ],
)
def test_parse_ass_rejects_unsupported_text_constructs(text: str, message: str) -> None:
    first_dialogue = ASS_SAMPLE.splitlines()[5]
    replacement = f"Dialogue: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,,{text}"
    content = ASS_SAMPLE.replace(first_dialogue, replacement, 1)

    with pytest.raises(SubtitleParseError, match=message):
        parse_ass(content)


def test_parse_ass_preserves_safe_literal_escapes() -> None:
    first_dialogue = ASS_SAMPLE.splitlines()[5]
    replacement = (
        r"Dialogue: 0,0:00:01.25,0:00:02.50,Default,,0,0,0,,"
        r"Path\\name \{item\}\hnext"
    )
    content = ASS_SAMPLE.replace(first_dialogue, replacement, 1)

    document = parse_ass(content)

    assert document.cues[0].text == "Path\\name {item} next"


@pytest.mark.parametrize(
    "timestamp",
    ["0:60:00.00", "0:00:60.00", "00:00:01,00", "0:00:01.000"],
)
def test_parse_ass_rejects_invalid_timestamps(timestamp: str) -> None:
    content = ASS_SAMPLE.replace("0:00:01.25", timestamp, 1)

    with pytest.raises(SubtitleParseError, match="Invalid ASS timestamp"):
        parse_ass(content)


def test_parse_ass_rejects_a_nonpositive_interval() -> None:
    content = ASS_SAMPLE.replace("0:00:02.50", "0:00:00.50", 1)

    with pytest.raises(SubtitleParseError, match="invalid time interval"):
        parse_ass(content)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (AssParseLimits(maximum_input_characters=len(ASS_SAMPLE) - 1), "character input limit"),
        (AssParseLimits(maximum_cues=1), "1 cue limit"),
        (AssParseLimits(maximum_cue_text_characters=5), "character text limit"),
        (AssParseLimits(maximum_line_characters=20), "character line limit"),
    ],
)
def test_parse_ass_enforces_parser_limits(limits: AssParseLimits, message: str) -> None:
    with pytest.raises(SubtitleParseError, match=message):
        parse_ass(ASS_SAMPLE, limits=limits)


def test_ass_parse_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="limits must be positive"):
        AssParseLimits(maximum_cues=0)


def test_read_ass_rejects_invalid_utf8(tmp_path: Path) -> None:
    subtitle = tmp_path / "invalid.ass"
    subtitle.write_bytes(b"[Script Info]\n\xff")

    with pytest.raises(SubtitleParseError, match="not valid UTF-8"):
        read_ass(subtitle)


def test_read_ass_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SubtitleParseError, match="Cannot read ASS subtitle"):
        read_ass(tmp_path / "missing.ass")


def test_read_ass_rejects_an_oversized_file(tmp_path: Path) -> None:
    subtitle = tmp_path / "oversized.ass"
    with subtitle.open("wb") as output:
        output.truncate(MAXIMUM_ASS_BYTES + 1)

    with pytest.raises(SubtitleParseError, match="20 MB input limit"):
        read_ass(subtitle)
