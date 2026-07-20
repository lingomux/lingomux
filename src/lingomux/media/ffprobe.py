from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.media.models import ChapterInfo, MediaReport, StreamInfo
from lingomux.process import run_command

FFPROBE_TIMEOUT_SECONDS = 30.0
GENERIC_AUDIO_HANDLER_NAMES = frozenset({"soundhandler", "audiohandler"})


def probe_media(path: Path) -> MediaReport:
    source = path.resolve()
    if not source.is_file():
        raise InvalidInputError(f"Media file does not exist: {source}")

    result = run_command(
        (
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            "-show_data_hash",
            "sha256",
            "-of",
            "json",
            source,
        ),
        timeout=FFPROBE_TIMEOUT_SECONDS,
    )
    try:
        payload: object = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ExternalToolError("ffprobe returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise ExternalToolError("ffprobe returned an unexpected document")
    return parse_probe_document(source, _mapping(cast(object, payload)))


def parse_probe_document(path: Path, payload: Mapping[str, object]) -> MediaReport:
    raw_format = _mapping(payload.get("format"))
    streams: list[StreamInfo] = []
    for item in _list(payload.get("streams")):
        raw = _mapping(item)
        if raw:
            streams.append(_parse_stream(raw))
    chapters: list[ChapterInfo] = []
    for item in _list(payload.get("chapters")):
        raw = _mapping(item)
        if raw:
            chapters.append(_parse_chapter(raw))

    return MediaReport(
        path=str(path),
        format_name=_string(raw_format.get("format_name")) or "unknown",
        format_long_name=_string(raw_format.get("format_long_name")),
        duration_seconds=_float(raw_format.get("duration")),
        size_bytes=_int(raw_format.get("size")),
        bit_rate=_int(raw_format.get("bit_rate")),
        streams=sorted(streams, key=lambda item: item.index),
        chapters=sorted(chapters, key=lambda item: item.start_seconds),
        tags=_string_mapping(raw_format.get("tags")),
    )


def _parse_stream(raw: Mapping[str, object]) -> StreamInfo:
    tags = _string_mapping(raw.get("tags"))
    language = tags.get("language", "und").strip().lower() or "und"
    kind = _string(raw.get("codec_type")) or "unknown"
    title = tags.get("title")
    if kind == "subtitle" and title is None:
        title = tags.get("handler_name")
    if kind == "audio" and title is None:
        handler_name = tags.get("handler_name")
        if (
            handler_name is not None
            and handler_name.strip().casefold() not in GENERIC_AUDIO_HANDLER_NAMES
        ):
            title = handler_name
    return StreamInfo(
        index=_int(raw.get("index")) or 0,
        kind=kind,
        codec=_string(raw.get("codec_name")) or "unknown",
        codec_long_name=_string(raw.get("codec_long_name")),
        profile=_string(raw.get("profile")),
        language=language,
        title=title,
        start_seconds=_float(raw.get("start_time")),
        duration_seconds=_float(raw.get("duration")),
        bit_rate=_int(raw.get("bit_rate")),
        width=_int(raw.get("width")),
        height=_int(raw.get("height")),
        pixel_format=_string(raw.get("pix_fmt")),
        sample_rate=_int(raw.get("sample_rate")),
        channels=_int(raw.get("channels")),
        channel_layout=_string(raw.get("channel_layout")),
        frame_rate=_frame_rate(raw),
        extradata_hash=_string(raw.get("extradata_hash")),
        disposition=_int_mapping(raw.get("disposition")),
        tags=tags,
    )


def _parse_chapter(raw: Mapping[str, object]) -> ChapterInfo:
    tags = _string_mapping(raw.get("tags"))
    return ChapterInfo(
        id=_int(raw.get("id")) or 0,
        start_seconds=_float(raw.get("start_time")) or 0.0,
        end_seconds=_float(raw.get("end_time")) or 0.0,
        title=tags.get("title"),
    )


def _frame_rate(raw: Mapping[str, object]) -> str | None:
    average = _string(raw.get("avg_frame_rate"))
    if average and average != "0/0":
        return average
    real = _string(raw.get("r_frame_rate"))
    return real if real and real != "0/0" else None


def _mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    raw = cast(dict[object, object], value)
    return {str(key): item for key, item in raw.items()}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _float(value: object) -> float | None:
    if not isinstance(value, str | int | float):
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _int(value: object) -> int | None:
    if not isinstance(value, str | int | float):
        return None
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        return None
    try:
        return int(value)
    except (OverflowError, ValueError):
        return None


def _string_mapping(value: object) -> dict[str, str]:
    return {key.lower(): str(item) for key, item in _mapping(value).items()}


def _int_mapping(value: object) -> dict[str, int]:
    result: dict[str, int] = {}
    for key, item in _mapping(value).items():
        parsed = _int(item)
        if parsed is not None:
            result[key] = parsed
    return result
