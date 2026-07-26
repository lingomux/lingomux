from __future__ import annotations

from pathlib import Path

from lingomux.errors import SubtitleParseError
from lingomux.process import run_command
from lingomux.subtitles.models import SubtitleCue, TimedDocument
from lingomux.subtitles.srt import MAXIMUM_SRT_BYTES, parse_srt, read_srt
from lingomux.subtitles.webvtt import read_webvtt

CONVERTIBLE_SUBTITLE_SUFFIXES = frozenset({".ass", ".ssa"})
RIGHT_TO_LEFT_EMBEDDING = "\u202b"
POP_DIRECTIONAL_FORMATTING = "\u202c"
BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def read_subtitle(path: Path, *, language: str = "und") -> TimedDocument:
    suffix = path.suffix.lower()
    if suffix == ".srt":
        return read_srt(path, language=language)
    if suffix == ".vtt":
        return read_webvtt(path, language=language)
    if suffix not in CONVERTIBLE_SUBTITLE_SUFFIXES:
        raise SubtitleParseError("Subtitle input must use .srt, .ass, .ssa, or .vtt")
    try:
        size = path.stat().st_size
    except OSError as error:
        raise SubtitleParseError(f"Cannot read subtitle: {path}") from error
    if size > MAXIMUM_SRT_BYTES:
        raise SubtitleParseError(
            f"Subtitle exceeds the {MAXIMUM_SRT_BYTES // 1_000_000} MB input limit: {path}"
        )
    result = run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            path.resolve(),
            "-f",
            "srt",
            "-",
        ),
        timeout=30,
    )
    return strip_ass_rtl_embeddings(parse_srt(result.stdout, language=language))


def strip_ass_rtl_embeddings(document: TimedDocument) -> TimedDocument:
    cues = [
        SubtitleCue(
            id=cue.id,
            start_us=cue.start_us,
            end_us=cue.end_us,
            text=_strip_balanced_rtl_embeddings(cue.text),
        )
        for cue in document.cues
    ]
    return TimedDocument(language=document.language, cues=cues)


def _strip_balanced_rtl_embeddings(text: str) -> str:
    if not set(text) & BIDI_CONTROLS:
        return text
    output: list[str] = []
    embedded = False
    for character in text:
        if character == RIGHT_TO_LEFT_EMBEDDING:
            if embedded:
                return text
            embedded = True
        elif character == POP_DIRECTIONAL_FORMATTING:
            if not embedded:
                return text
            embedded = False
        elif character in BIDI_CONTROLS or (character == "\n" and embedded):
            return text
        else:
            output.append(character)
    return text if embedded else "".join(output)
