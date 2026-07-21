from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from lingomux.errors import InvalidInputError, SubtitleParseError
from lingomux.languages import is_rtl_language
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles.models import SubtitleCue, TimedDocument

SRT_STYLE_TAG = re.compile(r"</?(?P<tag>i|b|u|s)>", flags=re.IGNORECASE)
ASS_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?$")
ASS_TIMESTAMP = re.compile(
    r"^(?P<hours>\d{1,3}):(?P<minutes>\d{2}):(?P<seconds>\d{2})\."
    r"(?P<centiseconds>\d{2})$"
)
ASS_OVERRIDE = re.compile(r"\{\\(?P<tag>i|b|u|s)(?P<enabled>0|1)\}")
MAXIMUM_ASS_BYTES = 20_000_000
RIGHT_TO_LEFT_EMBEDDING = "\u202b"
POP_DIRECTIONAL_FORMATTING = "\u202c"
ASS_EVENT_FORMAT = (
    "Layer",
    "Start",
    "End",
    "Style",
    "Name",
    "MarginL",
    "MarginR",
    "MarginV",
    "Effect",
    "Text",
)
SSA_EVENT_FORMAT = (
    "Marked",
    "Start",
    "End",
    "Style",
    "Name",
    "MarginL",
    "MarginR",
    "MarginV",
    "Effect",
    "Text",
)


@dataclass(frozen=True, slots=True)
class AssParseLimits:
    maximum_input_characters: int = 20_000_000
    maximum_cues: int = 100_000
    maximum_cue_text_characters: int = 100_000
    maximum_line_characters: int = 10_000

    def __post_init__(self) -> None:
        values = (
            self.maximum_input_characters,
            self.maximum_cues,
            self.maximum_cue_text_characters,
            self.maximum_line_characters,
        )
        if any(value < 1 for value in values):
            raise ValueError("ASS parse limits must be positive")


def read_ass(
    path: Path,
    *,
    language: str = "und",
    limits: AssParseLimits | None = None,
) -> TimedDocument:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_ASS_BYTES + 1)
        if len(raw_content) > MAXIMUM_ASS_BYTES:
            raise SubtitleParseError(
                f"Subtitle exceeds the {MAXIMUM_ASS_BYTES // 1_000_000} MB input limit: {path}"
            )
        content = raw_content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SubtitleParseError(f"ASS subtitle is not valid UTF-8: {path}") from error
    except OSError as error:
        raise SubtitleParseError(f"Cannot read ASS subtitle: {path}") from error
    return parse_ass(content, language=language, limits=limits)


def parse_ass(
    content: str,
    *,
    language: str = "und",
    limits: AssParseLimits | None = None,
) -> TimedDocument:
    rules = limits or AssParseLimits()
    if len(content) > rules.maximum_input_characters:
        raise SubtitleParseError(
            f"ASS exceeds the {rules.maximum_input_characters} character input limit"
        )
    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    _validate_ass_line_lengths(normalized, rules.maximum_line_characters)

    section: str | None = None
    seen_sections: set[str] = set()
    script_type: str | None = None
    event_format: tuple[str, ...] | None = None
    cues: list[SubtitleCue] = []
    for line_number, line in enumerate(normalized.split("\n"), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            raise SubtitleParseError("ASS comments are not supported")
        if stripped.startswith("[") and stripped.endswith("]"):
            section = _read_ass_section(stripped, seen_sections)
            if section == "Events" and script_type is None:
                raise SubtitleParseError("ASS Script Info must precede Events")
            continue
        if section is None:
            raise SubtitleParseError(f"ASS line {line_number} appears outside a section")
        if section == "Script Info":
            script_type = _read_script_info_line(line, script_type, line_number)
            continue
        if line.startswith("Format:"):
            if event_format is not None:
                raise SubtitleParseError("ASS Events contains more than one Format line")
            event_format = _read_event_format(line, script_type)
            continue
        if event_format is None:
            raise SubtitleParseError("ASS Events requires a Format line before events")
        if len(cues) >= rules.maximum_cues:
            raise SubtitleParseError(f"ASS exceeds the {rules.maximum_cues} cue limit")
        cues.append(
            _read_ass_event(
                line,
                line_number=line_number,
                event_format=event_format,
                cue_id=str(len(cues) + 1),
                maximum_text_characters=rules.maximum_cue_text_characters,
            )
        )
    if "Script Info" not in seen_sections or script_type is None:
        raise SubtitleParseError("ASS Script Info section is missing")
    if "Events" not in seen_sections:
        raise SubtitleParseError("ASS Events section is missing")
    if event_format is None:
        raise SubtitleParseError("ASS Events Format line is missing")
    return TimedDocument(language=language, cues=cues)


def _read_ass_section(section: str, seen_sections: set[str]) -> str:
    if section in {"[V4+ Styles]", "[V4 Styles]"}:
        raise SubtitleParseError("ASS style sections cannot be represented by TimedDocument")
    if section not in {"[Script Info]", "[Events]"}:
        raise SubtitleParseError(f"ASS section {section} is not supported")
    name = section[1:-1]
    if name in seen_sections:
        raise SubtitleParseError(f"ASS section {section} appears more than once")
    seen_sections.add(name)
    return name


def _read_script_info_line(line: str, script_type: str | None, line_number: int) -> str:
    key, separator, value = line.partition(":")
    if not separator:
        raise SubtitleParseError(f"ASS Script Info line {line_number} is invalid")
    if key.strip() != "ScriptType":
        raise SubtitleParseError(
            f"ASS Script Info field {key.strip()} cannot be represented by TimedDocument"
        )
    if script_type is not None:
        raise SubtitleParseError("ASS ScriptType appears more than once")
    normalized = value.strip()
    if normalized not in {"v4.00", "v4.00+"}:
        raise SubtitleParseError(f"ASS ScriptType {normalized} is not supported")
    return normalized


def _read_event_format(line: str, script_type: str | None) -> tuple[str, ...]:
    fields = tuple(field.strip() for field in line.removeprefix("Format:").split(","))
    expected = ASS_EVENT_FORMAT if script_type == "v4.00+" else SSA_EVENT_FORMAT
    if fields != expected:
        raise SubtitleParseError("ASS Events Format map is not supported")
    return fields


def _read_ass_event(
    line: str,
    *,
    line_number: int,
    event_format: tuple[str, ...],
    cue_id: str,
    maximum_text_characters: int,
) -> SubtitleCue:
    event_kind, separator, payload = line.partition(":")
    if not separator:
        raise SubtitleParseError(f"ASS event line {line_number} is invalid")
    if event_kind != "Dialogue":
        raise SubtitleParseError(f"ASS event type {event_kind} is not supported")
    fields = payload.lstrip().split(",", len(event_format) - 1)
    if len(fields) != len(event_format):
        raise SubtitleParseError(f"ASS Dialogue line {line_number} has too few fields")
    values = dict(zip(event_format, fields, strict=True))
    start_us = _parse_ass_timestamp(values["Start"].strip())
    end_us = _parse_ass_timestamp(values["End"].strip())
    _validate_ass_event_metadata(values, line_number)
    raw_text = values["Text"]
    if len(raw_text) > maximum_text_characters:
        raise SubtitleParseError(
            f"ASS cue {cue_id} exceeds the {maximum_text_characters} character text limit"
        )
    text = _decode_ass_text(raw_text, cue_id)
    if len(text) > maximum_text_characters:
        raise SubtitleParseError(
            f"ASS cue {cue_id} exceeds the {maximum_text_characters} character text limit"
        )
    if end_us <= start_us:
        raise SubtitleParseError(f"ASS cue {cue_id} has an invalid time interval")
    try:
        return SubtitleCue(id=cue_id, start_us=start_us, end_us=end_us, text=text)
    except ValidationError as error:
        raise SubtitleParseError(f"ASS cue {cue_id} contains unsupported text") from error


def _validate_ass_event_metadata(values: dict[str, str], line_number: int) -> None:
    layer_name = "Layer" if "Layer" in values else "Marked"
    expected_layer = "0" if layer_name == "Layer" else "Marked=0"
    if values[layer_name].strip() != expected_layer:
        raise SubtitleParseError(f"ASS Dialogue line {line_number} uses an unsupported layer")
    if values["Style"].strip() != "Default":
        raise SubtitleParseError(f"ASS Dialogue line {line_number} uses an unsupported style")
    if values["Name"]:
        raise SubtitleParseError(f"ASS Dialogue line {line_number} uses an unsupported speaker")
    for margin in ("MarginL", "MarginR", "MarginV"):
        value = values[margin].strip()
        if not value.isascii() or not value.isdecimal() or int(value) != 0:
            raise SubtitleParseError(f"ASS Dialogue line {line_number} uses unsupported margins")
    if values["Effect"]:
        raise SubtitleParseError(f"ASS Dialogue line {line_number} uses an unsupported effect")


def _decode_ass_text(text: str, cue_id: str) -> str:
    output: list[str] = []
    style_stack: list[str] = []
    position = 0
    while position < len(text):
        character = text[position]
        if character == "{":
            closing = text.find("}", position + 1)
            if closing == -1:
                raise SubtitleParseError(f"ASS cue {cue_id} has an unterminated override")
            override = text[position : closing + 1]
            match = ASS_OVERRIDE.fullmatch(override)
            if match is None:
                raise SubtitleParseError(f"ASS cue {cue_id} uses an unsupported override")
            tag = match.group("tag")
            enabled = match.group("enabled") == "1"
            if enabled:
                if tag in style_stack:
                    raise SubtitleParseError(f"ASS cue {cue_id} has unbalanced style overrides")
                style_stack.append(tag)
                output.append(f"<{tag}>")
            else:
                if not style_stack or style_stack.pop() != tag:
                    raise SubtitleParseError(f"ASS cue {cue_id} has unbalanced style overrides")
                output.append(f"</{tag}>")
            position = closing + 1
            continue
        if character == "}":
            raise SubtitleParseError(f"ASS cue {cue_id} has an unmatched closing brace")
        if character == "\\":
            if position + 1 >= len(text):
                raise SubtitleParseError(f"ASS cue {cue_id} has an incomplete escape")
            escaped = text[position + 1]
            replacements = {"N": "\n", "\\": "\\", "{": "{", "}": "}", "h": "\u00a0"}
            if escaped not in replacements:
                raise SubtitleParseError(f"ASS cue {cue_id} uses an unsupported escape")
            output.append(replacements[escaped])
            position += 2
            continue
        if character in "<>":
            raise SubtitleParseError(f"ASS cue {cue_id} contains unsupported angle brackets")
        output.append(character)
        position += 1
    if style_stack:
        raise SubtitleParseError(f"ASS cue {cue_id} has unbalanced style overrides")
    return "".join(output)


def _parse_ass_timestamp(value: str) -> int:
    match = ASS_TIMESTAMP.fullmatch(value)
    if match is None:
        raise SubtitleParseError(f"Invalid ASS timestamp: {value}")
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    if minutes >= 60 or seconds >= 60:
        raise SubtitleParseError(f"Invalid ASS timestamp: {value}")
    hours = int(match.group("hours"))
    centiseconds = int(match.group("centiseconds"))
    return (((hours * 60) + minutes) * 60 + seconds) * 1_000_000 + centiseconds * 10_000


def _validate_ass_line_lengths(content: str, maximum_characters: int) -> None:
    line_number = 1
    line_start = 0
    while True:
        line_end = content.find("\n", line_start)
        if line_end == -1:
            line_end = len(content)
        if line_end - line_start > maximum_characters:
            raise SubtitleParseError(
                f"ASS line {line_number} exceeds the {maximum_characters} character line limit"
            )
        if line_end == len(content):
            return
        line_number += 1
        line_start = line_end + 1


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
    right_to_left = is_rtl_language(document.language)
    events = [_render_event(cue, right_to_left=right_to_left) for cue in document.cues]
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


def _render_event(cue: SubtitleCue, *, right_to_left: bool = False) -> str:
    start_centiseconds = round(cue.start_us / 10_000)
    end_centiseconds = max(start_centiseconds + 1, round(cue.end_us / 10_000))
    return (
        f"Dialogue: 0,{_format_ass_time(start_centiseconds)},"
        f"{_format_ass_time(end_centiseconds)},Default,,0,0,0,,"
        f"{_render_event_text(cue.text, right_to_left=right_to_left)}"
    )


def _format_ass_time(total_centiseconds: int) -> str:
    hours, remainder = divmod(total_centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _render_event_text(text: str, *, right_to_left: bool = False) -> str:
    rendered = [RIGHT_TO_LEFT_EMBEDDING] if right_to_left else []
    position = 0
    for match in SRT_STYLE_TAG.finditer(text):
        rendered.append(
            _escape_ass_text(
                text[position : match.start()],
                right_to_left=right_to_left,
            )
        )
        tag = match.group("tag").lower()
        enabled = not match.group().startswith("</")
        rendered.append(f"{{\\{tag}{1 if enabled else 0}}}")
        position = match.end()
    rendered.append(_escape_ass_text(text[position:], right_to_left=right_to_left))
    if right_to_left:
        rendered.append(POP_DIRECTIONAL_FORMATTING)
    return "".join(rendered)


def _escape_ass_text(text: str, *, right_to_left: bool = False) -> str:
    line_break = r"\N"
    if right_to_left:
        line_break = POP_DIRECTIONAL_FORMATTING + line_break + RIGHT_TO_LEFT_EMBEDDING
    return (
        text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", line_break)
    )
