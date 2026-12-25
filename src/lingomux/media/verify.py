from __future__ import annotations

import hashlib
import math
import re
from array import array
from collections import Counter, defaultdict
from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer

from lingomux.errors import ExternalToolError, InvalidInputError, SubtitleParseError
from lingomux.languages import languages_match, media_language_code
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import run_command, run_command_streaming_stdout
from lingomux.subtitles import TimedDocument, lint_document, parse_srt, read_subtitle
from lingomux.subtitles.io import strip_ass_rtl_embeddings

STREAM_HASH_V1_LINE = re.compile(
    r"^(\d+),[^,\r\n]+,SHA256=([0-9a-fA-F]{64})$",
    re.IGNORECASE,
)
STREAM_HASH_V2_LINE = re.compile(r"^(\d+),\s*\d+,\s*([0-9a-fA-F]{64})$")
STREAM_START_TOLERANCE_SECONDS = 0.050
STREAM_DURATION_TOLERANCE_SECONDS = 0.050
PACKET_FINGERPRINT_TIMEOUT_SECONDS = 120.0
PACKET_TIMING_TOLERANCE_MICROSECONDS = 2_000
MAXIMUM_PACKET_LINE_BYTES = 4_096
MICROSECONDS_PER_SECOND = Decimal(1_000_000)
MISSING_PACKET_TIME = -(2**63)
TEXT_SUBTITLE_CODECS = frozenset({"ass", "mov_text", "ssa", "srt", "subrip", "text", "webvtt"})


class VerificationIssue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    message: str


def _freeze_verification_issues(
    value: Sequence[VerificationIssue],
) -> Sequence[VerificationIssue]:
    return tuple(value)


ImmutableVerificationIssues = Annotated[
    Sequence[VerificationIssue], AfterValidator(_freeze_verification_issues)
]


class VerificationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    input_stream_count: int
    output_stream_count: int
    subtitle_stream_index: int | None = None
    subtitle_is_default: bool | None = None
    subtitle_is_forced: bool | None = None
    issues: ImmutableVerificationIssues = Field(default_factory=tuple, validate_default=True)
    media_hashes_checked: int = 0
    decoded_seconds: float = 0.0

    @field_serializer("issues")
    def serialize_issues(self, value: Sequence[VerificationIssue]) -> list[VerificationIssue]:
        return list(value)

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
        not languages_match(new_subtitle.language, expected_language) or new_subtitle.title != title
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
            if new_subtitle.codec in {"ass", "ssa"}:
                actual_document = strip_ass_rtl_embeddings(actual_document)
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
        else:
            issues.extend(
                _target_subtitle_content_issues(
                    output,
                    new_subtitle,
                    language=language,
                )
            )

    hashes_checked = 0
    if hash_media:
        supported_pairs = [
            (source_stream, output_stream)
            for source_stream, output_stream in stream_mapping
            if source_stream.kind in {"video", "audio", "subtitle", "data"}
        ]
        source_timing = packet_timing_fingerprints(
            source,
            tuple(source_stream.index for source_stream, _ in supported_pairs),
        )
        output_candidates: list[tuple[StreamInfo, StreamInfo, str]] = []
        for (source_stream, output_stream), source_times in zip(
            supported_pairs,
            source_timing,
            strict=True,
        ):
            if source_times is None and source_stream.kind in {"subtitle", "data"}:
                continue
            if source_times is None:
                issues.append(
                    VerificationIssue(
                        code="stream-hash-unavailable",
                        message=(f"Cannot find packets for input stream {source_stream.index}"),
                    )
                )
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
            output_candidates.append((source_stream, output_stream, source_times))

        output_timing = packet_timing_fingerprints(
            output,
            tuple(output_stream.index for _, output_stream, _ in output_candidates),
        )
        hash_pairs: list[tuple[StreamInfo, StreamInfo, str, str]] = []
        for (source_stream, output_stream, source_times), output_times in zip(
            output_candidates,
            output_timing,
            strict=True,
        ):
            if output_times is None:
                issues.append(
                    VerificationIssue(
                        code="stream-hash-unavailable",
                        message=(
                            f"Cannot find output packets for input stream {source_stream.index}"
                        ),
                    )
                )
                continue
            hash_pairs.append((source_stream, output_stream, source_times, output_times))

        if hash_pairs:
            source_hashes = stream_hashes(
                source,
                tuple(source_stream.index for source_stream, _, _, _ in hash_pairs),
            )
            output_hashes = stream_hashes(
                output,
                tuple(output_stream.index for _, output_stream, _, _ in hash_pairs),
            )
        else:
            source_hashes = []
            output_hashes = []
        for (
            source_stream,
            output_stream,
            source_times,
            output_times,
        ), source_hash, output_hash in zip(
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
            if source_times != output_times:
                if not packet_timings_match(
                    source,
                    source_stream.index,
                    output,
                    output_stream.index,
                ):
                    issues.append(
                        VerificationIssue(
                            code="packet-timing",
                            message=(
                                f"Packet timing changed for input stream {source_stream.index}"
                            ),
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
        codec_parameter_changes = _codec_parameter_changes(source_stream, output_stream)
        if codec_parameter_changes:
            issues.append(
                VerificationIssue(
                    code="stream-codec-parameters",
                    message=(
                        f"Codec parameters changed for input stream {source_stream.index}: "
                        f"{'; '.join(codec_parameter_changes)}"
                    ),
                )
            )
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


def _target_subtitle_content_issues(
    output: Path,
    stream: StreamInfo,
    *,
    language: str,
) -> list[VerificationIssue]:
    if stream.codec.casefold() not in TEXT_SUBTITLE_CODECS:
        return [
            VerificationIssue(
                code="subtitle-content-unsupported",
                message=(f"Content checking is not supported for subtitle codec {stream.codec!r}"),
            )
        ]
    try:
        document = extract_subtitle_document(output, stream.index, language=language)
    except (ExternalToolError, InvalidInputError, SubtitleParseError):
        return [
            VerificationIssue(
                code="subtitle-content-unreadable",
                message=f"Cannot read text from subtitle stream {stream.index}",
            )
        ]
    if not document.cues:
        return [
            VerificationIssue(
                code="subtitle-content-empty",
                message=f"Subtitle stream {stream.index} contains no cues",
            )
        ]

    report = lint_document(document)
    return [
        VerificationIssue(
            code=f"subtitle-content-{issue.code}",
            message=(f"Subtitle stream {stream.index} {issue.severity.value}: {issue.message}"),
        )
        for issue in report.issues
    ]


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


def _codec_parameter_changes(source: StreamInfo, output: StreamInfo) -> tuple[str, ...]:
    if source.kind not in {"video", "audio", "subtitle", "data"}:
        return ()
    parameters: list[tuple[str, object | None, object | None]] = [
        ("profile", source.profile, output.profile),
    ]
    if source.kind == "video":
        parameters.extend(
            (
                ("width", source.width, output.width),
                ("height", source.height, output.height),
                ("pixel format", source.pixel_format, output.pixel_format),
            )
        )
    elif source.kind == "audio":
        parameters.extend(
            (
                ("sample rate", source.sample_rate, output.sample_rate),
                ("channels", source.channels, output.channels),
                ("channel layout", source.channel_layout, output.channel_layout),
            )
        )
    return tuple(
        f"{name} changed from {source_value!r} to {output_value!r}"
        for name, source_value, output_value in parameters
        if _known_parameter_changed(source_value, output_value)
    )


def _known_parameter_changed(source: object | None, output: object | None) -> bool:
    if source is None or output is None:
        return False
    if isinstance(source, str) and isinstance(output, str):
        return source.casefold() != output.casefold()
    return source != output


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
    version_two = "#version: 2" in lines
    if version_two and not any(line.lower() == "#hash: sha256" for line in lines):
        raise ExternalToolError("FFmpeg returned malformed stream hash output")
    data_lines = [line for line in lines if not line.startswith("#")]
    pattern = STREAM_HASH_V2_LINE if version_two else STREAM_HASH_V1_LINE
    matches = [pattern.fullmatch(line) for line in data_lines]
    if any(match is None for match in matches):
        raise ExternalToolError("FFmpeg returned malformed stream hash output")
    parsed = [
        (int(match.group(1)), match.group(2).lower()) for match in matches if match is not None
    ]
    if [index for index, _hash in parsed] != list(range(len(parsed))):
        raise ExternalToolError("FFmpeg returned malformed stream hash output")
    hashes = [hash_value for _index, hash_value in parsed]
    if len(hashes) != len(stream_indexes):
        raise ExternalToolError(
            f"FFmpeg returned {len(hashes)} hashes for {len(stream_indexes)} mapped streams"
        )
    return hashes


def packet_timing_fingerprints(
    path: Path,
    stream_indexes: tuple[int, ...],
) -> list[str | None]:
    if not stream_indexes:
        return []
    parser = _PacketTimingParser(stream_indexes)
    run_command_streaming_stdout(
        (
            "ffprobe",
            "-v",
            "error",
            "-show_packets",
            "-show_entries",
            "packet=stream_index,pts_time,dts_time,duration_time",
            "-of",
            "compact=p=0:nk=0",
            path.resolve(),
        ),
        parser.consume,
        timeout=PACKET_FINGERPRINT_TIMEOUT_SECONDS,
    )
    return parser.finish()


def packet_timings_match(
    source: Path,
    source_stream_index: int,
    output: Path,
    output_stream_index: int,
    *,
    tolerance_microseconds: int = PACKET_TIMING_TOLERANCE_MICROSECONDS,
) -> bool:
    if tolerance_microseconds < 0:
        raise InvalidInputError("Packet timing tolerance cannot be negative")
    source_values = _packet_timing_values(source, source_stream_index)
    output_values = _packet_timing_values(output, output_stream_index)
    if len(source_values) != len(output_values):
        return False
    for source_value, output_value in zip(source_values, output_values, strict=True):
        if source_value == MISSING_PACKET_TIME or output_value == MISSING_PACKET_TIME:
            if source_value != output_value:
                return False
        elif abs(source_value - output_value) > tolerance_microseconds:
            return False
    return True


def _packet_timing_values(path: Path, stream_index: int) -> array[int]:
    parser = _PacketTimingValueParser(stream_index)
    run_command_streaming_stdout(
        (
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            str(stream_index),
            "-show_packets",
            "-show_entries",
            "packet=stream_index,pts_time,dts_time,duration_time",
            "-of",
            "compact=p=0:nk=0",
            path.resolve(),
        ),
        parser.consume,
        timeout=PACKET_FINGERPRINT_TIMEOUT_SECONDS,
    )
    return parser.finish()


class _PacketTimingLineParser:
    def __init__(self) -> None:
        self._pending = bytearray()

    def consume(self, chunk: bytes) -> None:
        self._pending.extend(chunk)
        while True:
            newline = self._pending.find(b"\n")
            if newline < 0:
                if len(self._pending) > MAXIMUM_PACKET_LINE_BYTES:
                    raise ExternalToolError("ffprobe returned an oversized packet timing line")
                return
            if newline > MAXIMUM_PACKET_LINE_BYTES:
                raise ExternalToolError("ffprobe returned an oversized packet timing line")
            line = bytes(self._pending[:newline]).removesuffix(b"\r")
            del self._pending[: newline + 1]
            self._consume_line(line)

    def _finish_lines(self) -> None:
        if self._pending:
            if len(self._pending) > MAXIMUM_PACKET_LINE_BYTES:
                raise ExternalToolError("ffprobe returned an oversized packet timing line")
            self._consume_line(bytes(self._pending).removesuffix(b"\r"))
            self._pending.clear()

    def _consume_line(self, line: bytes) -> None:
        raise NotImplementedError


class _PacketTimingParser(_PacketTimingLineParser):
    def __init__(self, stream_indexes: tuple[int, ...]) -> None:
        super().__init__()
        if len(stream_indexes) != len(set(stream_indexes)):
            raise InvalidInputError("Packet timing stream indexes must be unique")
        self._stream_indexes = stream_indexes
        self._digests = {index: hashlib.sha256() for index in stream_indexes}
        self._packet_counts = {index: 0 for index in stream_indexes}
        self._first_pts: dict[int, int | None] = {index: None for index in stream_indexes}
        self._first_dts: dict[int, int | None] = {index: None for index in stream_indexes}

    def finish(self) -> list[str | None]:
        self._finish_lines()
        return [
            self._digests[index].hexdigest() if self._packet_counts[index] else None
            for index in self._stream_indexes
        ]

    def _consume_line(self, line: bytes) -> None:
        if not line:
            return
        stream_index, pts, dts, duration = _parse_packet_timing_line(line)
        if stream_index not in self._digests:
            return

        relative_pts = self._relative_time(stream_index, pts, self._first_pts)
        relative_dts = self._relative_time(stream_index, dts, self._first_dts)
        canonical = (
            f"{_time_token(relative_pts)}|{_time_token(relative_dts)}|{_time_token(duration)}\n"
        )
        self._digests[stream_index].update(canonical.encode("ascii"))
        self._packet_counts[stream_index] += 1

    @staticmethod
    def _relative_time(
        stream_index: int,
        value: int | None,
        first_values: dict[int, int | None],
    ) -> int | None:
        if value is None:
            return None
        first = first_values[stream_index]
        if first is None:
            first_values[stream_index] = value
            return 0
        return value - first


class _PacketTimingValueParser(_PacketTimingLineParser):
    def __init__(self, stream_index: int) -> None:
        super().__init__()
        self._stream_index = stream_index
        self._values = array("q")
        self._first_pts: int | None = None
        self._first_dts: int | None = None

    def finish(self) -> array[int]:
        self._finish_lines()
        return self._values

    def _consume_line(self, line: bytes) -> None:
        if not line:
            return
        stream_index, pts, dts, duration = _parse_packet_timing_line(line)
        if stream_index != self._stream_index:
            return
        relative_pts, self._first_pts = _relative_packet_time(pts, self._first_pts)
        relative_dts, self._first_dts = _relative_packet_time(dts, self._first_dts)
        self._values.extend(
            MISSING_PACKET_TIME if value is None else value
            for value in (relative_pts, relative_dts, duration)
        )


def _parse_packet_timing_line(
    line: bytes,
) -> tuple[int, int | None, int | None, int | None]:
    try:
        text = line.decode("ascii")
    except UnicodeDecodeError as error:
        raise ExternalToolError("ffprobe returned malformed packet timing output") from error
    expected = {"stream_index", "pts_time", "dts_time", "duration_time"}
    fields: dict[str, str] = {}
    for item in text.split("|"):
        key, separator, value = item.partition("=")
        if not separator or not key:
            raise ExternalToolError("ffprobe returned malformed packet timing output")
        if key not in expected:
            if key.startswith(("side_data/", "side_datum/")):
                continue
            raise ExternalToolError("ffprobe returned malformed packet timing output")
        if key in fields:
            raise ExternalToolError("ffprobe returned malformed packet timing output")
        fields[key] = value
    if fields.keys() != expected:
        raise ExternalToolError("ffprobe returned malformed packet timing output")
    try:
        stream_index = int(fields["stream_index"])
    except ValueError as error:
        raise ExternalToolError("ffprobe returned malformed packet timing output") from error
    return (
        stream_index,
        _packet_time_microseconds(fields["pts_time"]),
        _packet_time_microseconds(fields["dts_time"]),
        _packet_time_microseconds(fields["duration_time"]),
    )


def _relative_packet_time(
    value: int | None,
    first: int | None,
) -> tuple[int | None, int | None]:
    if value is None:
        return None, first
    if first is None:
        return 0, value
    return value - first, first


def _packet_time_microseconds(value: str) -> int | None:
    if value == "N/A":
        return None
    try:
        seconds = Decimal(value)
    except InvalidOperation as error:
        raise ExternalToolError("ffprobe returned malformed packet timing output") from error
    if not seconds.is_finite():
        raise ExternalToolError("ffprobe returned malformed packet timing output")
    return int((seconds * MICROSECONDS_PER_SECOND).to_integral_value(rounding=ROUND_HALF_EVEN))


def _time_token(value: int | None) -> str:
    return "N" if value is None else str(value)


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
