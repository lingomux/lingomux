from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.languages import matroska_language_code
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import run_command
from lingomux.subtitles import TimedDocument, parse_srt, read_srt


class VerificationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    message: str


class VerificationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_stream_count: int
    output_stream_count: int
    subtitle_stream_index: int | None = None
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
    hash_media: bool = False,
    decode_seconds: float = 0.0,
) -> VerificationReport:
    source_report = probe_media(source)
    output_report = probe_media(output)
    issues = _inventory_issues(source_report, output_report)
    expected_language = matroska_language_code(language)
    new_subtitle = _find_subtitle(
        output_report,
        expected_language,
        title,
        start_position=len(source_report.streams),
    )
    if new_subtitle is None:
        issues.append(
            VerificationIssue(
                code="subtitle-metadata",
                message=f"No subtitle track has language {expected_language} and title {title!r}",
            )
        )
    elif expected_subtitle is not None:
        expected_document = read_srt(expected_subtitle, language=language)
        actual_document = extract_subtitle_document(output, new_subtitle.index, language=language)
        expected_cues = [
            (cue.start_us, cue.end_us, cue.text.strip()) for cue in expected_document.cues
        ]
        actual_cues = [(cue.start_us, cue.end_us, cue.text.strip()) for cue in actual_document.cues]
        if actual_cues != expected_cues:
            issues.append(
                VerificationIssue(
                    code="subtitle-roundtrip",
                    message="Extracted subtitle text or timing differs from the sidecar",
                )
            )

    hashes_checked = 0
    if hash_media:
        for position, source_stream in enumerate(source_report.streams):
            if source_stream.kind not in {"video", "audio"}:
                continue
            if position >= len(output_report.streams):
                issues.append(
                    VerificationIssue(
                        code="stream-hash-unavailable",
                        message=(
                            f"Cannot hash missing output for input stream {source_stream.index}"
                        ),
                    )
                )
                continue
            output_stream = output_report.streams[position]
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
            source_hash = stream_hash(source, source_stream.index)
            output_hash = stream_hash(output, output_stream.index)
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
        issues=issues,
        media_hashes_checked=hashes_checked,
        decoded_seconds=decode_seconds,
    )


def _inventory_issues(source: MediaReport, output: MediaReport) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    if len(output.streams) != len(source.streams) + 1:
        issues.append(
            VerificationIssue(
                code="stream-count",
                message="Output must contain every input stream and exactly one new subtitle",
            )
        )
    for position, source_stream in enumerate(source.streams):
        if position >= len(output.streams):
            break
        output_stream = output.streams[position]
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
        if (source_stream.is_default, source_stream.is_forced) != (
            output_stream.is_default,
            output_stream.is_forced,
        ):
            issues.append(
                VerificationIssue(
                    code="stream-disposition",
                    message=(
                        f"Default or forced flag changed for input stream {source_stream.index}"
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


def _find_subtitle(
    report: MediaReport,
    language: str,
    title: str,
    *,
    start_position: int,
) -> StreamInfo | None:
    return next(
        (
            stream
            for stream in report.streams[start_position:]
            if stream.kind == "subtitle"
            if stream.language == language and stream.title == title
        ),
        None,
    )


def stream_hash(path: Path, stream_index: int) -> str:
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
    return "\n".join(lines)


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
