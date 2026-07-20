from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.languages import media_language_code
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import run_command
from lingomux.subtitles import TimedDocument, parse_srt, read_subtitle

STREAM_HASH_LINE = re.compile(r"^\d+,[^,\r\n]+,SHA256=([0-9a-fA-F]{64})$")
STREAM_START_TOLERANCE_SECONDS = 0.050
STREAM_DURATION_TOLERANCE_SECONDS = 0.050


class VerificationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    message: str


class VerificationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_stream_count: int
    output_stream_count: int
    subtitle_stream_index: int | None = None
    subtitle_is_default: bool | None = None
    subtitle_is_forced: bool | None = None
    issues: list[VerificationIssue] = []
    media_hashes_checked: int = 0
    decoded_seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return not self.issues


def verify_muxed_media(
    source: Path,
    output: Path,
    *,
    language: str,
    title: str,
    expected_subtitle: Path | None = None,
    default: bool = False,
    forced: bool = False,
    hash_media: bool = False,
    decode_seconds: float = 0.0,
) -> VerificationReport:
    if not math.isfinite(decode_seconds) or decode_seconds < 0:
        raise InvalidInputError("Decode seconds must be a finite nonnegative number")
    source_report = probe_media(source)
    output_report = probe_media(output)
    stream_mapping = _map_streams_by_kind(source_report, output_report)
    issues = _inventory_issues(source_report, output_report, stream_mapping)
    expected_language = media_language_code(language, output_report.format_name)
    new_subtitle = _new_subtitle(source_report, output_report)
    if new_subtitle is not None and (
        new_subtitle.language.casefold() != expected_language.casefold()
        or new_subtitle.title != title
    ):
        new_subtitle = None
    if new_subtitle is None:
        issues.append(
            VerificationIssue(
                code="subtitle-metadata",
                message=f"No subtitle track has language {expected_language} and title {title!r}",
            )
        )
    else:
        if (new_subtitle.is_default, new_subtitle.is_forced) != (default, forced):
            issues.append(
                VerificationIssue(
                    code="subtitle-disposition",
                    message=(
                        "New subtitle default or forced flag does not match the requested value"
                    ),
                )
            )
        if expected_subtitle is not None:
            expected_document = read_subtitle(expected_subtitle, language=language)
            actual_document = extract_subtitle_document(
                output, new_subtitle.index, language=language
            )
            expected_cues = [
                (cue.start_us, cue.end_us, cue.text.strip()) for cue in expected_document.cues
            ]
            actual_cues = [
                (cue.start_us, cue.end_us, cue.text.strip()) for cue in actual_document.cues
            ]
            if actual_cues != expected_cues:
                issues.append(
                    VerificationIssue(
                        code="subtitle-roundtrip",
                        message="Extracted subtitle text or timing differs from the sidecar",
                    )
                )

    hashes_checked = 0
    if hash_media:
        hash_pairs: list[tuple[StreamInfo, StreamInfo]] = []
        for source_stream, output_stream in stream_mapping:
            if source_stream.kind not in {"video", "audio"}:
                continue
            if output_stream is None:
                issues.append(
                    VerificationIssue(
                        code="stream-hash-unavailable",
                        message=(
                            f"Cannot hash missing output for input stream {source_stream.index}"
                        ),
                    )
                )
                continue
            if (source_stream.kind, source_stream.codec) != (
                output_stream.kind,
                output_stream.codec,
            ):
                issues.append(
                    VerificationIssue(
                        code="stream-hash-unavailable",
                        message=(
                            f"Cannot compare packet hashes for changed input stream "
                            f"{source_stream.index}"
                        ),
                    )
                )
                continue
            hash_pairs.append((source_stream, output_stream))
        if hash_pairs:
            source_hashes = stream_hashes(
                source,
                tuple(source_stream.index for source_stream, _ in hash_pairs),
            )
            output_hashes = stream_hashes(
                output,
                tuple(output_stream.index for _, output_stream in hash_pairs),
            )
        else:
            source_hashes = []
            output_hashes = []
        for (source_stream, _), source_hash, output_hash in zip(
            hash_pairs,
            source_hashes,
            output_hashes,
            strict=True,
        ):
            hashes_checked += 1
            if source_hash != output_hash:
                issues.append(
                    VerificationIssue(
                        code="stream-hash",
                        message=f"Packet hash changed for input stream {source_stream.index}",
                    )
                )

    if decode_seconds > 0:
        decode_media(output, seconds=decode_seconds)

    return VerificationReport(
        input_stream_count=len(source_report.streams),
        output_stream_count=len(output_report.streams),
        subtitle_stream_index=new_subtitle.index if new_subtitle else None,
        subtitle_is_default=new_subtitle.is_default if new_subtitle else None,
        subtitle_is_forced=new_subtitle.is_forced if new_subtitle else None,
        issues=issues,
        media_hashes_checked=hashes_checked,
        decoded_seconds=decode_seconds,
    )


def _inventory_issues(
    source: MediaReport,
    output: MediaReport,
    stream_mapping: list[tuple[StreamInfo, StreamInfo | None]],
) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    source_counts = Counter(stream.kind for stream in source.streams)
    expected_counts = source_counts.copy()
    expected_counts["subtitle"] += 1
    output_counts = Counter(stream.kind for stream in output.streams)
    if output_counts != expected_counts:
        issues.append(
            VerificationIssue(
                code="stream-count",
                message="Output must contain every input stream and exactly one new subtitle",
            )
        )
    for source_stream, output_stream in stream_mapping:
        if output_stream is None:
            issues.append(
                VerificationIssue(
                    code="stream-inventory",
                    message=f"Input stream {source_stream.index} is missing from the output",
                )
            )
            continue
        if (source_stream.kind, source_stream.codec) != (output_stream.kind, output_stream.codec):
            issues.append(
                VerificationIssue(
                    code="stream-inventory",
                    message=(
                        f"Input stream {source_stream.index} changed from "
                        f"{source_stream.kind}/{source_stream.codec} to "
                        f"{output_stream.kind}/{output_stream.codec}"
                    ),
                )
            )
            continue
        if (source_stream.language, source_stream.title) != (
            output_stream.language,
            output_stream.title,
        ):
            issues.append(
                VerificationIssue(
                    code="stream-metadata",
                    message=f"Language or title changed for input stream {source_stream.index}",
                )
            )
        changed_dispositions = _changed_disposition_fields(source_stream, output_stream)
        if changed_dispositions:
            rendered_dispositions = ", ".join(changed_dispositions)
            issues.append(
                VerificationIssue(
                    code="stream-disposition",
                    message=(
                        f"Disposition flags changed for input stream {source_stream.index}: "
                        f"{rendered_dispositions}"
                    ),
                )
            )
        timing_changes = _stream_timing_changes(source_stream, output_stream)
        if timing_changes:
            issues.append(
                VerificationIssue(
                    code="stream-timing",
                    message=(
                        f"Timing changed for input stream {source_stream.index}: "
                        f"{'; '.join(timing_changes)}"
                    ),
                )
            )
        if source_stream.kind == "attachment":
            if source_stream.extradata_hash is None or output_stream.extradata_hash is None:
                issues.append(
                    VerificationIssue(
                        code="attachment-hash-unavailable",
                        message=(
                            f"Cannot compare payload hashes for input attachment "
                            f"stream {source_stream.index}"
                        ),
                    )
                )
            elif source_stream.extradata_hash.casefold() != output_stream.extradata_hash.casefold():
                issues.append(
                    VerificationIssue(
                        code="attachment-hash",
                        message=(
                            f"Payload changed for input attachment stream {source_stream.index}"
                        ),
                    )
                )
    if len(source.chapters) != len(output.chapters):
        issues.append(
            VerificationIssue(
                code="chapter-count",
                message="Chapter count changed in the output",
            )
        )
    else:
        for source_chapter, output_chapter in zip(source.chapters, output.chapters, strict=True):
            if (
                abs(source_chapter.start_seconds - output_chapter.start_seconds) > 0.001
                or abs(source_chapter.end_seconds - output_chapter.end_seconds) > 0.001
                or source_chapter.title != output_chapter.title
            ):
                issues.append(
                    VerificationIssue(
                        code="chapter-metadata",
                        message=f"Chapter {source_chapter.id} changed in the output",
                    )
                )
    return issues


def _changed_disposition_fields(
    source: StreamInfo,
    output: StreamInfo,
) -> tuple[str, ...]:
    fields = source.disposition.keys() | output.disposition.keys()
    return tuple(
        sorted(
            field
            for field in fields
            if source.disposition.get(field, 0) != output.disposition.get(field, 0)
        )
    )


def _stream_timing_changes(source: StreamInfo, output: StreamInfo) -> tuple[str, ...]:
    changes: list[str] = []
    if source.start_seconds is not None and output.start_seconds is not None:
        start_difference = abs(source.start_seconds - output.start_seconds)
        if _exceeds_tolerance(start_difference, STREAM_START_TOLERANCE_SECONDS):
            changes.append(f"start time differs by {start_difference:.6f} seconds")
    if source.duration_seconds is not None and output.duration_seconds is not None:
        duration_difference = abs(source.duration_seconds - output.duration_seconds)
        if _exceeds_tolerance(duration_difference, STREAM_DURATION_TOLERANCE_SECONDS):
            changes.append(f"duration differs by {duration_difference:.6f} seconds")
    return tuple(changes)


def _exceeds_tolerance(difference: float, tolerance: float) -> bool:
    return difference > tolerance and not math.isclose(
        difference,
        tolerance,
        rel_tol=0.0,
        abs_tol=1e-9,
    )


def _map_streams_by_kind(
    source: MediaReport,
    output: MediaReport,
) -> list[tuple[StreamInfo, StreamInfo | None]]:
    output_by_kind: dict[str, list[StreamInfo]] = defaultdict(list)
    for stream in output.streams:
        output_by_kind[stream.kind].append(stream)
    positions: Counter[str] = Counter()
    mapping: list[tuple[StreamInfo, StreamInfo | None]] = []
    for source_stream in source.streams:
        position = positions[source_stream.kind]
        matching_kind = output_by_kind[source_stream.kind]
        output_stream = matching_kind[position] if position < len(matching_kind) else None
        mapping.append((source_stream, output_stream))
        positions[source_stream.kind] += 1
    return mapping


def _new_subtitle(source: MediaReport, output: MediaReport) -> StreamInfo | None:
    source_counts = Counter(stream.kind for stream in source.streams)
    expected_counts = source_counts.copy()
    expected_counts["subtitle"] += 1
    output_counts = Counter(stream.kind for stream in output.streams)
    if output_counts != expected_counts:
        return None
    subtitles = output.streams_of_type("subtitle")
    return subtitles[source_counts["subtitle"]]


def stream_hash(path: Path, stream_index: int) -> str:
    return stream_hashes(path, (stream_index,))[0]


def stream_hashes(path: Path, stream_indexes: tuple[int, ...]) -> list[str]:
    if not stream_indexes:
        return []
    maps = tuple(item for index in stream_indexes for item in ("-map", f"0:{index}"))
    result = run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            path.resolve(),
            *maps,
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        )
    )
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    matches = [STREAM_HASH_LINE.fullmatch(line) for line in lines]
    if any(match is None for match in matches):
        raise ExternalToolError("FFmpeg returned malformed stream hash output")
    hashes = [match.group(1).lower() for match in matches if match is not None]
    if len(hashes) != len(stream_indexes):
        raise ExternalToolError(
            f"FFmpeg returned {len(hashes)} hashes for {len(stream_indexes)} mapped streams"
        )
    return hashes


def extract_subtitle_document(
    path: Path,
    stream_index: int,
    *,
    language: str,
) -> TimedDocument:
    result = run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            path.resolve(),
            "-map",
            f"0:{stream_index}",
            "-c:s",
            "srt",
            "-f",
            "srt",
            "-",
        )
    )
    return parse_srt(result.stdout, language=language)


def decode_media(path: Path, *, seconds: float) -> None:
    run_command(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-xerror",
            "-i",
            path.resolve(),
            "-t",
            f"{seconds:g}",
            "-map",
            "0:v?",
            "-map",
            "0:a?",
            "-f",
            "null",
            "-",
        )
    )
