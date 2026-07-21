from __future__ import annotations

from lingomux.errors import InvalidInputError
from lingomux.languages import languages_match
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.ocr.models import BitmapSubtitleCodec

BITMAP_CODECS = frozenset(codec.value for codec in BitmapSubtitleCodec)


def bitmap_subtitle_streams(report: MediaReport) -> tuple[StreamInfo, ...]:
    return tuple(
        stream
        for stream in report.streams
        if stream.kind == "subtitle" and stream.codec.casefold() in BITMAP_CODECS
    )


def select_bitmap_subtitle_stream(
    report: MediaReport,
    *,
    stream_index: int | None = None,
    language: str | None = None,
) -> StreamInfo:
    candidates = bitmap_subtitle_streams(report)
    if stream_index is not None:
        selected = [stream for stream in candidates if stream.index == stream_index]
        if not selected:
            raise InvalidInputError(f"Bitmap subtitle stream {stream_index} was not found")
        return selected[0]
    if language is not None:
        candidates = tuple(
            stream for stream in candidates if languages_match(stream.language, language)
        )
    if not candidates:
        detail = f" for language {language}" if language is not None else ""
        raise InvalidInputError(f"No bitmap subtitle stream was found{detail}")
    defaults = [stream for stream in candidates if stream.is_default]
    if len(defaults) == 1:
        return defaults[0]
    if len(candidates) == 1:
        return candidates[0]
    indexes = ", ".join(str(stream.index) for stream in candidates)
    raise InvalidInputError(f"Bitmap subtitle selection is ambiguous: {indexes}")
