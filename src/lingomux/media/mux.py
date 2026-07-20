from __future__ import annotations

import os
import unicodedata
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, LingoMuxError
from lingomux.languages import matroska_language_code, normalize_language_tag
from lingomux.media.ffprobe import probe_media
from lingomux.media.verify import VerificationReport, verify_muxed_media
from lingomux.paths import prepare_output, temporary_sibling
from lingomux.process import run_command
from lingomux.subtitles import lint_document, read_srt


class MuxResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    output: str
    language: str
    title: str
    verification: VerificationReport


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
    document = read_srt(sidecar, language=language)
    lint_report = lint_document(document)
    if lint_report.error_count:
        raise InvalidInputError(
            f"Subtitle has {lint_report.error_count} blocking lint errors; run lingomux lint"
        )

    target = prepare_output(
        output,
        inputs=(source, sidecar),
        overwrite=overwrite,
        suffix=".mkv",
    )
    normalized_language = normalize_language_tag(language)
    container_language = matroska_language_code(normalized_language)
    media_report = probe_media(source)
    if default and any(stream.is_default for stream in media_report.streams_of_type("subtitle")):
        raise InvalidInputError(
            "A source subtitle is already default; changing its disposition is not supported"
        )
    subtitle_position = len(media_report.streams_of_type("subtitle"))
    dispositions = (
        "+".join(name for name, enabled in (("default", default), ("forced", forced)) if enabled)
        or "0"
    )
    temporary = temporary_sibling(target)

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
                f"-metadata:s:s:{subtitle_position}",
                f"language={container_language}",
                f"-metadata:s:s:{subtitle_position}",
                f"title={normalized_title}",
                f"-disposition:s:{subtitle_position}",
                dispositions,
                "-f",
                "matroska",
                temporary,
            )
        )
        verification = verify_muxed_media(
            source,
            temporary,
            language=normalized_language,
            title=normalized_title,
            expected_subtitle=sidecar,
            default=default,
            forced=forced,
        )
        if not verification.passed:
            detail = "; ".join(issue.message for issue in verification.issues)
            raise InvalidInputError(f"Mux verification failed: {detail}")
        os.replace(temporary, target)
    except (LingoMuxError, OSError):
        if temporary.exists():
            temporary.unlink()
        raise

    return MuxResult(
        output=str(target),
        language=normalized_language,
        title=normalized_title,
        verification=verification,
    )
