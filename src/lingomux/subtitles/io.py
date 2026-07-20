from __future__ import annotations

from pathlib import Path

from lingomux.errors import SubtitleParseError
from lingomux.process import run_command
from lingomux.subtitles.models import TimedDocument
from lingomux.subtitles.srt import MAXIMUM_SRT_BYTES, parse_srt, read_srt
from lingomux.subtitles.webvtt import read_webvtt

CONVERTIBLE_SUBTITLE_SUFFIXES = frozenset({".ass", ".ssa"})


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
    return parse_srt(result.stdout, language=language)
