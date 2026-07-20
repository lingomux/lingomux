from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from lingomux.errors import InvalidInputError, SubtitleParseError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles.models import SubtitleCue, TimedDocument

TIMING_LINE = re.compile(
    r"^(?P<start>\d{1,3}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*"
    r"(?P<end>\d{1,3}:\d{2}:\d{2}[,.]\d{3})\s*$"
)
TIMESTAMP = re.compile(
    r"^(?P<hours>\d{1,3}):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{3})$"
)
MAXIMUM_SRT_BYTES = 20_000_000
BLOCK_SEPARATOR = re.compile(r"\n(?:[^\S\n]*\n)+")


@dataclass(frozen=True, slots=True)
class SrtParseLimits:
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
            raise ValueError("SRT parse limits must be positive")


def read_srt(
    path: Path,
    *,
    language: str = "und",
    limits: SrtParseLimits | None = None,
) -> TimedDocument:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_SRT_BYTES + 1)
        if len(raw_content) > MAXIMUM_SRT_BYTES:
            raise SubtitleParseError(
                f"Subtitle exceeds the {MAXIMUM_SRT_BYTES // 1_000_000} MB input limit: {path}"
            )
        content = raw_content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SubtitleParseError(f"Subtitle is not valid UTF-8: {path}") from error
    except OSError as error:
        raise SubtitleParseError(f"Cannot read subtitle: {path}") from error
    return parse_srt(content, language=language, limits=limits)


def parse_srt(
    content: str,
    *,
    language: str = "und",
    limits: SrtParseLimits | None = None,
) -> TimedDocument:
    rules = limits or SrtParseLimits()
    if len(content) > rules.maximum_input_characters:
        raise SubtitleParseError(
            f"Subtitle exceeds the {rules.maximum_input_characters} character input limit"
        )
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    _validate_line_lengths(normalized, rules.maximum_line_characters)
    normalized = normalized.strip()
    if not normalized:
        return TimedDocument(language=language)

    cues: list[SubtitleCue] = []
    for position, block in enumerate(_cue_blocks(normalized), start=1):
        if position > rules.maximum_cues:
            raise SubtitleParseError(f"Subtitle exceeds the {rules.maximum_cues} cue limit")
        lines = block.splitlines()
        if len(lines) < 3:
            raise SubtitleParseError(f"Cue block {position} has fewer than three lines")
        cue_id = lines[0].strip()
        if not cue_id:
            raise SubtitleParseError(f"Cue block {position} has no ID")
        match = TIMING_LINE.fullmatch(lines[1].strip())
        if match is None:
            raise SubtitleParseError(f"Cue {cue_id} has an invalid timing line")
        text_lines = lines[2:]
        text_character_count = sum(len(line) for line in text_lines) + len(text_lines) - 1
        if text_character_count > rules.maximum_cue_text_characters:
            raise SubtitleParseError(
                f"Cue {cue_id} exceeds the {rules.maximum_cue_text_characters} character text limit"
            )
        text = "\n".join(text_lines).strip()
        if not text:
            raise SubtitleParseError(f"Cue {cue_id} has no text")
        try:
            cues.append(
                SubtitleCue(
                    id=cue_id,
                    start_us=_parse_timestamp(match.group("start")),
                    end_us=_parse_timestamp(match.group("end")),
                    text=text,
                )
            )
        except ValidationError as error:
            raise SubtitleParseError(f"Cue {cue_id} has an invalid time interval") from error
    try:
        return TimedDocument(language=language, cues=cues)
    except ValidationError as error:
        raise SubtitleParseError("Subtitle cue IDs must be unique") from error


def _cue_blocks(content: str) -> Iterator[str]:
    start = 0
    for separator in BLOCK_SEPARATOR.finditer(content):
        yield content[start : separator.start()]
        start = separator.end()
    yield content[start:]


def _validate_line_lengths(content: str, maximum_characters: int) -> None:
    line_number = 1
    line_start = 0
    while True:
        line_end = content.find("\n", line_start)
        if line_end == -1:
            line_end = len(content)
        if line_end - line_start > maximum_characters:
            raise SubtitleParseError(
                f"Subtitle line {line_number} exceeds the {maximum_characters} character line limit"
            )
        if line_end == len(content):
            return
        line_number += 1
        line_start = line_end + 1


def render_srt(document: TimedDocument) -> str:
    blocks = [
        "\n".join(
            (
                cue.id,
                f"{_format_timestamp(cue.start_us)} --> {_format_timestamp(cue.end_us)}",
                cue.text,
            )
        )
        for cue in document.cues
    ]
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_srt(
    document: TimedDocument,
    path: Path,
    *,
    overwrite: bool = False,
    inputs: tuple[Path, ...] = (),
) -> Path:
    try:
        target = prepare_output(path, inputs=inputs, overwrite=overwrite, suffix=".srt")
    except InvalidInputError as error:
        raise SubtitleParseError(str(error)) from error
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(render_srt(document), encoding="utf-8", newline="\n")
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except InvalidInputError as error:
        if temporary.exists():
            temporary.unlink()
        raise SubtitleParseError(str(error)) from error
    except OSError as error:
        if temporary.exists():
            temporary.unlink()
        raise SubtitleParseError(f"Cannot write subtitle: {target}") from error
    return target


def _parse_timestamp(value: str) -> int:
    match = TIMESTAMP.fullmatch(value)
    if match is None:
        raise SubtitleParseError(f"Invalid SRT timestamp: {value}")
    hours = int(match.group("hours"))
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    millis = int(match.group("millis"))
    if minutes >= 60 or seconds >= 60:
        raise SubtitleParseError(f"Invalid SRT timestamp: {value}")
    return (((hours * 60) + minutes) * 60 + seconds) * 1_000_000 + millis * 1_000


def _format_timestamp(value_us: int) -> str:
    if value_us % 1_000:
        raise SubtitleParseError("SRT timestamps require millisecond precision")
    if value_us >= 1_000 * 3_600_000_000:
        raise SubtitleParseError("SRT timestamps cannot reach 1000 hours")
    total_millis = value_us // 1_000
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
