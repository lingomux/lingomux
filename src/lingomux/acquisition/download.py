from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.acquisition.archive import (
    ArchivePolicy,
    extract_inspected_subtitle_archive,
    inspect_subtitle_archive,
    select_subtitle_archive_entry,
)
from lingomux.acquisition.provider import SubtitleDownloadResult
from lingomux.errors import InvalidInputError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles import read_subtitle

SUPPORTED_DOWNLOAD_SUFFIXES = frozenset({".ass", ".srt", ".ssa", ".sub", ".vtt", ".zip"})
PARSEABLE_DOWNLOAD_SUFFIXES = frozenset({".ass", ".srt", ".ssa", ".vtt"})
DOWNLOAD_MEDIA_TYPES = {
    ".ass": "text/x-ssa",
    ".srt": "application/x-subrip",
    ".ssa": "text/x-ssa",
    ".vtt": "text/vtt",
}


class SubtitleDownloadEncoding(StrEnum):
    UTF8 = "utf-8"
    WINDOWS_1256 = "windows-1256"
    WINDOWS_1252 = "windows-1252"


class SubtitleDownloadPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    maximum_download_bytes: int = Field(default=20_000_000, gt=0)
    maximum_cues: int = Field(default=100_000, gt=0, le=1_000_000)
    source_encoding: SubtitleDownloadEncoding = SubtitleDownloadEncoding.UTF8


@dataclass(frozen=True, slots=True)
class PreparedSubtitleDownload:
    result: SubtitleDownloadResult
    archive_member: str | None


def prepare_subtitle_download(
    result: SubtitleDownloadResult,
    working_directory: Path,
    *,
    archive_member: str | None = None,
    policy: SubtitleDownloadPolicy | None = None,
) -> PreparedSubtitleDownload:
    """Select a download and return supported text as UTF-8 bytes."""
    rules = policy or SubtitleDownloadPolicy()
    _validate_download_size(result, rules)
    suffix = Path(result.file_name).suffix.casefold()
    if suffix != ".zip":
        if archive_member is not None:
            raise InvalidInputError("Archive member selection requires a ZIP download")
        if suffix in PARSEABLE_DOWNLOAD_SUFFIXES:
            normalized = _utf8_content(result.content, Path(result.file_name), rules)
            if normalized != result.content:
                result = result.model_copy(update={"content": normalized})
        return PreparedSubtitleDownload(result=result, archive_member=None)

    try:
        working_directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InvalidInputError(
            f"Cannot create subtitle download directory: {working_directory}"
        ) from error
    archive_path = write_subtitle_download(
        result,
        working_directory / result.file_name,
        policy=rules,
    )
    inspection = inspect_subtitle_archive(
        archive_path,
        policy=ArchivePolicy(maximum_archive_bytes=rules.maximum_download_bytes),
    )
    selected = select_subtitle_archive_entry(inspection, member_path=archive_member)
    extraction = extract_inspected_subtitle_archive(
        inspection,
        output_directory=working_directory / "archive",
    )
    extracted = next(
        item
        for item in extraction.entries
        if item.archive_path.casefold() == selected.path.casefold()
    )
    extracted_path = Path(extracted.output_path)
    try:
        content = extracted_path.read_bytes()
    except OSError as error:
        raise InvalidInputError(
            f"Cannot read selected subtitle archive member: {selected.path}"
        ) from error
    normalized = _utf8_content(content, extracted_path, rules)
    if normalized != content:
        try:
            extracted_path.write_bytes(normalized)
        except OSError as error:
            raise InvalidInputError(
                f"Cannot convert selected subtitle archive member: {selected.path}"
            ) from error
    _validate_text_subtitle(extracted_path, rules)
    prepared = result.model_copy(
        update={
            "file_name": Path(selected.path).name,
            "media_type": DOWNLOAD_MEDIA_TYPES[selected.suffix],
            "content": normalized,
        }
    )
    return PreparedSubtitleDownload(result=prepared, archive_member=selected.path)


def write_subtitle_download(
    result: SubtitleDownloadResult,
    output: Path,
    *,
    overwrite: bool = False,
    policy: SubtitleDownloadPolicy | None = None,
) -> Path:
    rules = policy or SubtitleDownloadPolicy()
    _validate_download_size(result, rules)
    source_suffix = Path(result.file_name).suffix.casefold()
    output_suffix = output.suffix.casefold()
    if output_suffix not in SUPPORTED_DOWNLOAD_SUFFIXES:
        allowed = ", ".join(sorted(SUPPORTED_DOWNLOAD_SUFFIXES))
        raise InvalidInputError(f"Downloaded subtitle output must use one of: {allowed}")
    if source_suffix and output_suffix != source_suffix:
        raise InvalidInputError(
            f"Downloaded file uses {source_suffix}, but output uses {output_suffix}"
        )
    target = prepare_output(output, overwrite=overwrite)
    staged = temporary_sibling(target)
    try:
        content = result.content
        if output_suffix in PARSEABLE_DOWNLOAD_SUFFIXES:
            content = _utf8_content(content, target, rules)
        staged.write_bytes(content)
        _validate_staged_download(staged, rules)
        promote_outputs(((staged, target),), overwrite=overwrite)
    except OSError as error:
        raise InvalidInputError(f"Cannot write downloaded subtitle: {target}") from error
    finally:
        staged.unlink(missing_ok=True)
    return target


def _validate_download_size(
    result: SubtitleDownloadResult,
    policy: SubtitleDownloadPolicy,
) -> None:
    if result.size_bytes > policy.maximum_download_bytes:
        raise InvalidInputError(
            f"Downloaded subtitle exceeds the {policy.maximum_download_bytes} byte limit"
        )


def _validate_staged_download(path: Path, policy: SubtitleDownloadPolicy) -> None:
    suffix = path.suffix.casefold()
    if suffix == ".zip":
        inspect_subtitle_archive(
            path,
            policy=ArchivePolicy(maximum_archive_bytes=policy.maximum_download_bytes),
        )
        return
    if suffix not in PARSEABLE_DOWNLOAD_SUFFIXES:
        return
    _validate_text_subtitle(path, policy)


def _utf8_content(content: bytes, path: Path, policy: SubtitleDownloadPolicy) -> bytes:
    encoding = policy.source_encoding
    codec = "utf-8-sig" if encoding == SubtitleDownloadEncoding.UTF8 else encoding.value
    try:
        decoded = content.decode(codec)
    except UnicodeDecodeError as error:
        raise InvalidInputError(
            f"Downloaded subtitle is not valid {encoding.value.upper()}: {path.name}"
        ) from error
    normalized = content if encoding == SubtitleDownloadEncoding.UTF8 else decoded.encode("utf-8")
    if len(normalized) > policy.maximum_download_bytes:
        raise InvalidInputError(
            f"Downloaded subtitle exceeds the {policy.maximum_download_bytes} byte limit"
        )
    return normalized


def _validate_text_subtitle(path: Path, policy: SubtitleDownloadPolicy) -> None:
    document = read_subtitle(path)
    if not document.cues:
        raise InvalidInputError("Downloaded subtitle contains no cues")
    if len(document.cues) > policy.maximum_cues:
        raise InvalidInputError(f"Downloaded subtitle exceeds the {policy.maximum_cues} cue limit")
