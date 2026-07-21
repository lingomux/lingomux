from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest import MonkeyPatch

from lingomux.errors import SubtitleParseError
from lingomux.paths import promote_outputs
from lingomux.subtitles import AssStyle, SubtitleCue, TimedDocument, render_ass, write_ass


def document() -> TimedDocument:
    return TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(
                id="1",
                start_us=1_230_000,
                end_us=3_450_000,
                text="<i>سلام</i>\n{literal} \\ path",
            )
        ],
    )


def test_render_ass_writes_style_and_safe_event_text() -> None:
    output = render_ass(
        document(),
        AssStyle(
            font_name="Vazirmatn",
            font_size=52,
            primary_color="#F0E0D0",
            background_color="#10203080",
            bold=True,
            strikeout=True,
            scale_x=110,
            scale_y=95,
            spacing=1.5,
            angle=-2,
            opaque_box=True,
            alignment=8,
            margin_vertical=72,
            wrap_style=2,
        ),
    )

    assert "PlayResX: 1920" in output
    assert "WrapStyle: 2" in output
    assert "Style: Default,Vazirmatn,52,&H00D0E0F0" in output
    assert ",-1,110,95,1.5,-2,3," in output
    assert ",8,80,80,72,1" in output
    assert "Dialogue: 0,0:00:01.23,0:00:03.45" in output
    assert "\u202b" + r"{\i1}سلام{\i0}" + "\u202c" + r"\N" in output
    assert "\u202b" + r"\{literal\} \\ path" + "\u202c" in output


def test_write_ass_uses_a_utf8_byte_order_mark(tmp_path: Path) -> None:
    output = write_ass(document(), tmp_path / "persian.ass")

    assert output.read_bytes().startswith(b"\xef\xbb\xbf")


def test_write_ass_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    output = tmp_path / "persian.ass"

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.subtitles.ass.promote_outputs", race_before_promotion)

    with pytest.raises(SubtitleParseError, match="appeared while the job was running"):
        write_ass(document(), output)

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_write_ass_overwrite_replaces_an_existing_output(tmp_path: Path) -> None:
    output = tmp_path / "persian.ass"
    output.write_text("old subtitle", encoding="utf-8")

    write_ass(document(), output, overwrite=True)

    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    assert "old subtitle" not in output.read_text(encoding="utf-8-sig")
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def test_render_ass_preserves_a_nonzero_short_interval() -> None:
    short = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000, text="Short")],
    )

    output = render_ass(short)

    assert "Dialogue: 0,0:00:00.00,0:00:00.01" in output


def test_render_ass_sets_rtl_direction_for_each_visual_line() -> None:
    rtl_document = TimedDocument(
        language="fa",
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="سلام.\nخوبی؟")],
    )

    output = render_ass(rtl_document)

    assert "\u202bسلام.\u202c\\N\u202bخوبی؟\u202c" in output


def test_render_ass_does_not_change_ltr_direction() -> None:
    ltr_document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Hello.")],
    )

    output = render_ass(ltr_document)

    assert "\u202b" not in output
    assert "\u202c" not in output


@pytest.mark.parametrize(
    "style",
    [
        {"font_name": "Bad,Font"},
        {"font_size": 2},
        {"primary_color": "white"},
        {"alignment": 10},
        {"margin_vertical": -1},
        {"scale_x": 0},
        {"spacing": 51},
        {"wrap_style": 4},
    ],
)
def test_ass_style_rejects_invalid_settings(style: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AssStyle.model_validate(style)
