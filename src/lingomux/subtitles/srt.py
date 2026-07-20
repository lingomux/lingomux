from __future__ import annotations

import re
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


def read_srt(path: Path, *, language: str = "und") -> TimedDocument:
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
    return parse_srt(content, language=language)


def parse_srt(content: str, *, language: str = "und") -> TimedDocument:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return TimedDocument(language=language)

    cues: list[SubtitleCue] = []
    for position, block in enumerate(re.split(r"\n(?:[^\S\n]*\n)+", normalized), start=1):
        lines = block.splitlines()
        if len(lines) < 3:
            raise SubtitleParseError(f"Cue block {position} has fewer than three lines")
        cue_id = lines[0].strip()
        if not cue_id:
            raise SubtitleParseError(f"Cue block {position} has no ID")
        match = TIMING_LINE.fullmatch(lines[1].strip())
        if match is None:
            raise SubtitleParseError(f"Cue {cue_id} has an invalid timing line")
        text = "\n".join(lines[2:]).strip()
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
