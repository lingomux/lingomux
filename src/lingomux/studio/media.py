from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.media.extract import TEXT_SUBTITLE_CODECS
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.ocr.models import BitmapSubtitleCodec
from lingomux.studio.models import (
    StudioMediaInspection,
    StudioMediaStream,
    StudioSubtitleKind,
)
from lingomux.studio.workspace import StudioWorkspace

MediaProbe = Callable[[Path], MediaReport]
BITMAP_SUBTITLE_CODECS = frozenset(codec.value for codec in BitmapSubtitleCodec)


def inspect_workspace_media(
    workspace: StudioWorkspace,
    value: str,
    *,
    probe: MediaProbe = probe_media,
) -> StudioMediaInspection:
    if not value or len(value) > 32_768:
        raise InvalidInputError("Media path is required")
    source = workspace.resolve(value)
    if not source.is_file():
        raise InvalidInputError("Media path must be a file in the Studio workspace")
    report = probe(source)
    return StudioMediaInspection(
        path=workspace.relative(source),
        format_name=sanitize_external_text(
            report.format_long_name or report.format_name, limit=500
        ),
        duration_seconds=report.duration_seconds,
        streams=tuple(_studio_stream(stream) for stream in report.streams),
    )


def _studio_stream(stream: StreamInfo) -> StudioMediaStream:
    return StudioMediaStream(
        index=stream.index,
        kind=sanitize_external_text(stream.kind, limit=100),
        codec=sanitize_external_text(stream.codec, limit=100),
        language=sanitize_external_text(stream.language, limit=100) or "und",
        title=(sanitize_external_text(stream.title, limit=500) if stream.title else None),
        is_default=stream.is_default,
        is_forced=stream.is_forced,
        subtitle_kind=_subtitle_kind(stream),
        width=stream.width,
        height=stream.height,
        channels=stream.channels,
        channel_layout=(
            sanitize_external_text(stream.channel_layout, limit=100)
            if stream.channel_layout
            else None
        ),
    )


def _subtitle_kind(stream: StreamInfo) -> StudioSubtitleKind | None:
    if stream.kind != "subtitle":
        return None
    codec = stream.codec.casefold()
    if codec in TEXT_SUBTITLE_CODECS:
        return StudioSubtitleKind.TEXT
    if codec in BITMAP_SUBTITLE_CODECS:
        return StudioSubtitleKind.BITMAP
    return StudioSubtitleKind.UNKNOWN
