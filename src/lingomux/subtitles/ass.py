from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import InvalidInputError, SubtitleParseError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles.models import SubtitleCue, TimedDocument

SRT_STYLE_TAG = re.compile(r"</?(?P<tag>i|b|u|s)>", flags=re.IGNORECASE)
ASS_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?$")


class AssStyle(BaseModel):
    model_config = ConfigDict(frozen=True)

    font_name: str = "Arial"
    font_size: float = Field(default=48.0, ge=8, le=200)
    primary_color: str = Field(default="#FFFFFF", pattern=ASS_COLOR.pattern)
    outline_color: str = Field(default="#000000", pattern=ASS_COLOR.pattern)
    background_color: str = Field(default="#00000080", pattern=ASS_COLOR.pattern)
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikeout: bool = False
    scale_x: float = Field(default=100.0, ge=10, le=500)
    scale_y: float = Field(default=100.0, ge=10, le=500)
    spacing: float = Field(default=0.0, ge=-50, le=50)
    angle: float = Field(default=0.0, ge=-360, le=360)
    opaque_box: bool = False
    outline: float = Field(default=2.0, ge=0, le=10)
    shadow: float = Field(default=0.0, ge=0, le=10)
    alignment: int = Field(default=2, ge=1, le=9)
    margin_left: int = Field(default=80, ge=0, le=2_000)
    margin_right: int = Field(default=80, ge=0, le=2_000)
    margin_vertical: int = Field(default=60, ge=0, le=2_000)
    play_resolution_x: int = Field(default=1_920, ge=16, le=16_384)
    play_resolution_y: int = Field(default=1_080, ge=16, le=16_384)
    wrap_style: int = Field(default=0, ge=0, le=3)

    @model_validator(mode="after")
    def validate_font_name(self) -> AssStyle:
        normalized = self.font_name.strip()
        if not normalized:
            raise ValueError("font name cannot be empty")
        if "," in normalized or any(
            unicodedata.category(character) == "Cc" for character in normalized
        ):
            raise ValueError("font name cannot contain commas or control characters")
        if normalized != self.font_name:
            object.__setattr__(self, "font_name", normalized)
        return self


def render_ass(document: TimedDocument, style: AssStyle | None = None) -> str:
    selected_style = style or AssStyle()
    header = _render_header(selected_style)
    events = [_render_event(cue) for cue in document.cues]
    return header + "\n".join(events) + ("\n" if events else "")


def write_ass(
    document: TimedDocument,
    path: Path,
    *,
    style: AssStyle | None = None,
    overwrite: bool = False,
    inputs: tuple[Path, ...] = (),
) -> Path:
    try:
        target = prepare_output(path, inputs=inputs, overwrite=overwrite, suffix=".ass")
    except InvalidInputError as error:
        raise SubtitleParseError(str(error)) from error
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(
            render_ass(document, style),
            encoding="utf-8-sig",
            newline="\n",
        )
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except InvalidInputError as error:
        temporary.unlink(missing_ok=True)
        raise SubtitleParseError(str(error)) from error
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise SubtitleParseError(f"Cannot write ASS subtitle: {target}") from error
    return target


def _render_header(style: AssStyle) -> str:
    bold = -1 if style.bold else 0
    italic = -1 if style.italic else 0
    underline = -1 if style.underline else 0
    strikeout = -1 if style.strikeout else 0
    border_style = 3 if style.opaque_box else 1
    return (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {style.play_resolution_x}\n"
        f"PlayResY: {style.play_resolution_y}\n"
        f"WrapStyle: {style.wrap_style}\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Default,{style.font_name},{style.font_size:g},"
        f"{_ass_color(style.primary_color)},&H000000FF,{_ass_color(style.outline_color)},"
        f"{_ass_color(style.background_color)},{bold},{italic},{underline},{strikeout},"
        f"{style.scale_x:g},{style.scale_y:g},{style.spacing:g},{style.angle:g},"
        f"{border_style},"
        f"{style.outline:g},{style.shadow:g},{style.alignment},{style.margin_left},"
        f"{style.margin_right},{style.margin_vertical},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def _ass_color(value: str) -> str:
    red = value[1:3]
    green = value[3:5]
    blue = value[5:7]
    opacity = int(value[7:9], 16) if len(value) == 9 else 255
    ass_alpha = 255 - opacity
    return f"&H{ass_alpha:02X}{blue.upper()}{green.upper()}{red.upper()}"


def _render_event(cue: SubtitleCue) -> str:
    start_centiseconds = round(cue.start_us / 10_000)
    end_centiseconds = max(start_centiseconds + 1, round(cue.end_us / 10_000))
    return (
        f"Dialogue: 0,{_format_ass_time(start_centiseconds)},"
        f"{_format_ass_time(end_centiseconds)},Default,,0,0,0,,{_render_event_text(cue.text)}"
    )


def _format_ass_time(total_centiseconds: int) -> str:
    hours, remainder = divmod(total_centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _render_event_text(text: str) -> str:
    rendered: list[str] = []
    position = 0
    for match in SRT_STYLE_TAG.finditer(text):
        rendered.append(_escape_ass_text(text[position : match.start()]))
        tag = match.group("tag").lower()
        enabled = not match.group().startswith("</")
        rendered.append(f"{{\\{tag}{1 if enabled else 0}}}")
        position = match.end()
    rendered.append(_escape_ass_text(text[position:]))
    return "".join(rendered)


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")
