from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, LingoMuxError
from lingomux.languages import media_language_code, normalize_language_tag
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport
from lingomux.media.verify import VerificationReport, verify_muxed_media
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.process import run_command
from lingomux.subtitles import lint_document, read_subtitle


class MuxResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    output: str
    language: str
    title: str
    container: str
    default: bool
    forced: bool
    verification: VerificationReport


@dataclass(frozen=True, slots=True)
class ContainerSettings:
    muxer: str
    format_name: str


def validate_subtitle_title(title: str) -> str:
    normalized = title.strip()
    if not normalized:
        raise InvalidInputError("Subtitle title cannot be empty")
    if any(unicodedata.category(character) == "Cc" for character in normalized):
        raise InvalidInputError("Subtitle title cannot contain control characters")
    return normalized


def mux_subtitle(
    media: Path,
    subtitle: Path,
    *,
    output: Path,
    language: str,
    title: str,
    default: bool = False,
    forced: bool = False,
    overwrite: bool = False,
) -> MuxResult:
    source = media.resolve()
    sidecar = subtitle.resolve()
    normalized_title = validate_subtitle_title(title)
    document = read_subtitle(sidecar, language=language)
    lint_report = lint_document(document)
    if lint_report.error_count:
        raise InvalidInputError(
            f"Subtitle has {lint_report.error_count} blocking lint errors; run lingomux lint"
        )

    container = _container_settings(output)
    target = prepare_output(
        output,
        inputs=(source, sidecar),
        overwrite=overwrite,
    )
    normalized_language = normalize_language_tag(language)
    container_language = media_language_code(normalized_language, container.format_name)
    media_report = probe_media(source)
    _validate_container_streams(media_report, container)
    if default and any(stream.is_default for stream in media_report.streams_of_type("subtitle")):
        raise InvalidInputError(
            "A source subtitle is already default; changing its disposition is not supported"
        )
    subtitle_position = len(media_report.streams_of_type("subtitle"))
    effective_default = default or (container.muxer == "mp4" and subtitle_position == 0)
    dispositions = (
        "+".join(
            name
            for name, enabled in (("default", effective_default), ("forced", forced))
            if enabled
        )
        or "0"
    )
    temporary = temporary_sibling(target)
    subtitle_codec_arguments: tuple[str, ...] = ()
    subtitle_codec = _new_subtitle_codec(container, sidecar)
    if subtitle_codec is not None:
        subtitle_codec_arguments = (
            f"-c:s:{subtitle_position}",
            subtitle_codec,
        )
    handler_metadata_arguments: tuple[str, ...] = ()
    if container.muxer == "mp4":
        handler_metadata_arguments = (
            f"-metadata:s:s:{subtitle_position}",
            f"handler_name={normalized_title}",
        )

    try:
        run_command(
            (
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-i",
                source,
                "-i",
                sidecar,
                "-map",
                "0",
                "-map",
                "1:0",
                "-map_metadata",
                "0",
                "-map_chapters",
                "0",
                "-c",
                "copy",
                *subtitle_codec_arguments,
                f"-metadata:s:s:{subtitle_position}",
                f"language={container_language}",
                f"-metadata:s:s:{subtitle_position}",
                f"title={normalized_title}",
                *handler_metadata_arguments,
                f"-disposition:s:{subtitle_position}",
                dispositions,
                "-f",
                container.muxer,
                temporary,
            )
        )
        verification = verify_muxed_media(
            source,
            temporary,
            language=normalized_language,
            title=normalized_title,
            expected_subtitle=sidecar,
            default=effective_default,
            forced=forced,
        )
        if not verification.passed:
            detail = "; ".join(issue.message for issue in verification.issues)
            raise InvalidInputError(f"Mux verification failed: {detail}")
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except (LingoMuxError, OSError):
        if temporary.exists():
            temporary.unlink()
        raise

    return MuxResult(
        output=str(target),
        language=normalized_language,
        title=normalized_title,
        container=container.muxer,
        default=effective_default,
        forced=forced,
        verification=verification,
    )


def _container_settings(output: Path) -> ContainerSettings:
    suffix = output.suffix.lower()
    if suffix == ".mkv":
        return ContainerSettings(
            muxer="matroska",
            format_name="matroska",
        )
    if suffix in {".mp4", ".m4v", ".mov"}:
        return ContainerSettings(
            muxer="mp4",
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
        )
    raise InvalidInputError("Output must use .mkv, .mp4, .m4v, or .mov")


def _new_subtitle_codec(container: ContainerSettings, sidecar: Path) -> str | None:
    suffix = sidecar.suffix.lower()
    if container.muxer == "mp4":
        if suffix in {".ass", ".ssa"}:
            raise InvalidInputError(
                "MP4 mov_text cannot preserve ASS or SSA styling; use MKV output"
            )
        return "mov_text"
    if suffix == ".vtt":
        return "srt"
    return None


def _validate_container_streams(
    report: MediaReport,
    container: ContainerSettings,
) -> None:
    if container.muxer == "matroska":
        return
    incompatible: list[str] = []
    for stream in report.streams:
        if stream.kind == "attachment":
            incompatible.append(f"attachment stream {stream.index}")
        elif stream.kind == "subtitle" and stream.codec != "mov_text":
            incompatible.append(f"subtitle stream {stream.index} ({stream.codec})")
    if incompatible:
        details = ", ".join(incompatible)
        raise InvalidInputError(f"MP4 output cannot preserve {details}")
