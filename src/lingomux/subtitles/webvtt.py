from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from lingomux.errors import InvalidInputError, SubtitleParseError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles.models import SubtitleCue, TimedDocument

MAXIMUM_WEBVTT_BYTES = 20_000_000
BLOCK_SEPARATOR = re.compile(r"\n(?:[^\S\n]*\n)+")
TIMESTAMP_VALUE = r"(?:\d{2,}:\d{2}:\d{2}[.,]\d{3}|\d{2}:\d{2}[.,]\d{3})"
TIMING_LINE = re.compile(
    rf"^(?P<start>{TIMESTAMP_VALUE})[ \t]+-->[ \t]+(?P<end>{TIMESTAMP_VALUE})"
    r"(?P<settings>[ \t]+\S.*)?$"
)
INLINE_TAG = re.compile(r"<[^<>\r\n]*>")
VOICE_OPEN_TAG = re.compile(r"<v[ \t]+(?P<annotation>[^<>&\r\n]+)>")
EMPHASIS_TAGS = frozenset({"b", "i", "u"})


@dataclass(frozen=True, slots=True)
class WebVttParseLimits:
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
            raise ValueError("WebVTT parse limits must be positive")


@dataclass(frozen=True, slots=True)
class _ParsedCue:
    position: int
    cue_id: str | None
    start_us: int
    end_us: int
    text: str


def read_webvtt(
    path: Path,
    *,
    language: str = "und",
    limits: WebVttParseLimits | None = None,
) -> TimedDocument:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_WEBVTT_BYTES + 1)
        if len(raw_content) > MAXIMUM_WEBVTT_BYTES:
            raise SubtitleParseError(
                f"Subtitle exceeds the {MAXIMUM_WEBVTT_BYTES // 1_000_000} MB input limit: {path}"
            )
        content = raw_content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SubtitleParseError(f"WebVTT subtitle is not valid UTF-8: {path}") from error
    except OSError as error:
        raise SubtitleParseError(f"Cannot read WebVTT subtitle: {path}") from error
    return parse_webvtt(content, language=language, limits=limits)


def parse_webvtt(
    content: str,
    *,
    language: str = "und",
    limits: WebVttParseLimits | None = None,
) -> TimedDocument:
    rules = limits or WebVttParseLimits()
    if len(content) > rules.maximum_input_characters:
        raise SubtitleParseError(
            f"WebVTT exceeds the {rules.maximum_input_characters} character input limit"
        )
    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    _validate_line_lengths(normalized, rules.maximum_line_characters)
    body = _read_header(normalized)
    if not body.strip():
        return TimedDocument(language=language)

    parsed_cues: list[_ParsedCue] = []
    for position, block in enumerate(_cue_blocks(body), start=1):
        first_line = block.partition("\n")[0].strip()
        _reject_unsupported_block(first_line)
        if len(parsed_cues) >= rules.maximum_cues:
            raise SubtitleParseError(f"WebVTT exceeds the {rules.maximum_cues} cue limit")
        parsed_cues.append(_parse_cue(block, position, rules))
    return _build_document(parsed_cues, language)


def render_webvtt(document: TimedDocument) -> str:
    blocks: list[str] = []
    for cue in document.cues:
        if "-->" in cue.id:
            raise SubtitleParseError(f"Cue {cue.id} has an invalid WebVTT ID")
        _validate_inline_markup(cue.text, f"Cue {cue.id}")
        blocks.append(
            "\n".join(
                (
                    cue.id,
                    f"{_format_timestamp(cue.start_us)} --> {_format_timestamp(cue.end_us)}",
                    cue.text,
                )
            )
        )
    return "WEBVTT\n\n" + "\n\n".join(blocks) + ("\n" if blocks else "")


def write_webvtt(
    document: TimedDocument,
    path: Path,
    *,
    overwrite: bool = False,
    inputs: tuple[Path, ...] = (),
) -> Path:
    try:
        target = prepare_output(path, inputs=inputs, overwrite=overwrite, suffix=".vtt")
    except InvalidInputError as error:
        raise SubtitleParseError(str(error)) from error
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(render_webvtt(document), encoding="utf-8", newline="\n")
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except InvalidInputError as error:
        temporary.unlink(missing_ok=True)
        raise SubtitleParseError(str(error)) from error
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise SubtitleParseError(f"Cannot write WebVTT subtitle: {target}") from error
    return target


def _read_header(content: str) -> str:
    header_end = content.find("\n")
    header = content if header_end == -1 else content[:header_end]
    if header != "WEBVTT":
        if header.startswith("WEBVTT"):
            raise SubtitleParseError("WebVTT header metadata is not supported")
        raise SubtitleParseError("WebVTT signature is missing")
    if header_end == -1:
        return ""
    remainder = content[header_end + 1 :]
    if not remainder:
        return ""
    separator_end = remainder.find("\n")
    if separator_end == -1:
        if remainder.startswith("Region:"):
            raise SubtitleParseError("WebVTT REGION blocks are not supported")
        if remainder.strip():
            raise SubtitleParseError("WebVTT header must end with a blank line")
        return ""
    if remainder[:separator_end].startswith("Region:"):
        raise SubtitleParseError("WebVTT REGION blocks are not supported")
    if remainder[:separator_end].strip():
        raise SubtitleParseError("WebVTT header must end with a blank line")
    return remainder[separator_end + 1 :]


def _cue_blocks(content: str) -> Iterator[str]:
    start = 0
    for separator in BLOCK_SEPARATOR.finditer(content):
        block = content[start : separator.start()]
        if block.strip():
            yield block
        start = separator.end()
    block = content[start:]
    if block.strip():
        yield block


def _reject_unsupported_block(first_line: str) -> None:
    if first_line == "STYLE":
        raise SubtitleParseError("WebVTT STYLE blocks are not supported")
    if first_line == "REGION" or first_line.startswith(("REGION ", "REGION\t")):
        raise SubtitleParseError("WebVTT REGION blocks are not supported")
    if first_line == "NOTE" or first_line.startswith(("NOTE ", "NOTE\t")):
        raise SubtitleParseError("WebVTT NOTE blocks are not supported")


def _parse_cue(block: str, position: int, rules: WebVttParseLimits) -> _ParsedCue:
    lines = block.splitlines()
    first_timing = TIMING_LINE.fullmatch(lines[0].strip())
    cue_id: str | None
    timing_index: int
    if first_timing is not None or "-->" in lines[0]:
        cue_id = None
        timing_index = 0
    else:
        cue_id = lines[0]
        timing_index = 1
        if cue_id != cue_id.strip() or "-->" in cue_id:
            raise SubtitleParseError(f"Cue block {position} has an invalid WebVTT ID")
    cue_name = f"Cue {cue_id}" if cue_id is not None else f"Cue block {position}"
    if len(lines) <= timing_index:
        raise SubtitleParseError(f"{cue_name} has no WebVTT timing line")
    match = TIMING_LINE.fullmatch(lines[timing_index].strip())
    if match is None:
        raise SubtitleParseError(f"{cue_name} has an invalid WebVTT timing line")
    if match.group("settings") is not None:
        raise SubtitleParseError(f"{cue_name} uses unsupported WebVTT settings")
    text_lines = lines[timing_index + 1 :]
    if not text_lines:
        raise SubtitleParseError(f"{cue_name} has no text")
    text_character_count = sum(len(line) for line in text_lines) + len(text_lines) - 1
    if text_character_count > rules.maximum_cue_text_characters:
        raise SubtitleParseError(
            f"{cue_name} exceeds the {rules.maximum_cue_text_characters} character text limit"
        )
    text = "\n".join(text_lines)
    if not text.strip():
        raise SubtitleParseError(f"{cue_name} has no text")
    _validate_inline_markup(text, cue_name)
    start_us = _parse_timestamp(match.group("start"))
    end_us = _parse_timestamp(match.group("end"))
    if end_us <= start_us:
        raise SubtitleParseError(f"{cue_name} has an invalid time interval")
    return _ParsedCue(position, cue_id, start_us, end_us, text)


def _build_document(parsed_cues: list[_ParsedCue], language: str) -> TimedDocument:
    explicit_ids = [cue.cue_id for cue in parsed_cues if cue.cue_id is not None]
    if len(explicit_ids) != len(set(explicit_ids)):
        raise SubtitleParseError("WebVTT cue IDs must be unique")
    used_ids = set(explicit_ids)
    cues: list[SubtitleCue] = []
    for parsed in parsed_cues:
        cue_id = parsed.cue_id or _anonymous_cue_id(parsed.position, used_ids)
        used_ids.add(cue_id)
        try:
            cues.append(
                SubtitleCue(
                    id=cue_id,
                    start_us=parsed.start_us,
                    end_us=parsed.end_us,
                    text=parsed.text,
                )
            )
        except ValidationError as error:
            raise SubtitleParseError(
                f"Cue block {parsed.position} cannot be represented safely"
            ) from error
    return TimedDocument(language=language, cues=cues)


def _anonymous_cue_id(position: int, used_ids: set[str]) -> str:
    candidate = str(position)
    if candidate not in used_ids:
        return candidate
    stem = f"vtt-{position}"
    candidate = stem
    suffix = 2
    while candidate in used_ids:
        candidate = f"{stem}-{suffix}"
        suffix += 1
    return candidate


def _validate_inline_markup(text: str, cue_name: str) -> None:
    stack: list[str] = []
    position = 0
    for match in INLINE_TAG.finditer(text):
        if any(character in text[position : match.start()] for character in "<>"):
            raise SubtitleParseError(f"{cue_name} contains an unsupported WebVTT inline tag")
        tag = match.group()
        if tag in {f"<{name}>" for name in EMPHASIS_TAGS}:
            stack.append(tag[1])
        elif tag in {f"</{name}>" for name in EMPHASIS_TAGS}:
            name = tag[2]
            if not stack or stack.pop() != name:
                raise SubtitleParseError(f"{cue_name} has unbalanced WebVTT inline tags")
        elif tag == "</v>":
            if not stack or stack.pop() != "v":
                raise SubtitleParseError(f"{cue_name} has unbalanced WebVTT inline tags")
        else:
            voice = VOICE_OPEN_TAG.fullmatch(tag)
            if voice is None or not _safe_voice_annotation(voice.group("annotation")):
                raise SubtitleParseError(f"{cue_name} contains an unsupported WebVTT inline tag")
            stack.append("v")
        position = match.end()
    if any(character in text[position:] for character in "<>"):
        raise SubtitleParseError(f"{cue_name} contains an unsupported WebVTT inline tag")
    if stack:
        raise SubtitleParseError(f"{cue_name} has unbalanced WebVTT inline tags")


def _safe_voice_annotation(annotation: str) -> bool:
    if annotation != annotation.strip() or len(annotation) > 128:
        return False
    return not any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"} for character in annotation
    )


def _parse_timestamp(value: str) -> int:
    components = value.replace(",", ".").split(":")
    if len(components) == 2:
        hours = 0
        minutes_text, seconds_text = components
    else:
        hours_text, minutes_text, seconds_text = components
        hours = int(hours_text)
    seconds_whole, millis_text = seconds_text.split(".")
    minutes = int(minutes_text)
    seconds = int(seconds_whole)
    millis = int(millis_text)
    if minutes >= 60 or seconds >= 60:
        raise SubtitleParseError(f"Invalid WebVTT timestamp: {value}")
    return (((hours * 60) + minutes) * 60 + seconds) * 1_000_000 + millis * 1_000


def _format_timestamp(value_us: int) -> str:
    if value_us % 1_000:
        raise SubtitleParseError("WebVTT timestamps require millisecond precision")
    total_millis = value_us // 1_000
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def _validate_line_lengths(content: str, maximum_characters: int) -> None:
    line_number = 1
    line_start = 0
    while True:
        line_end = content.find("\n", line_start)
        if line_end == -1:
            line_end = len(content)
        if line_end - line_start > maximum_characters:
            raise SubtitleParseError(
                f"WebVTT line {line_number} exceeds the {maximum_characters} character line limit"
            )
        if line_end == len(content):
            return
        line_number += 1
        line_start = line_end + 1
