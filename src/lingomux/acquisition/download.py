from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lingomux.acquisition.archive import (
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


@dataclass(frozen=True, slots=True)
class PreparedSubtitleDownload:
    result: SubtitleDownloadResult
    archive_member: str | None


def prepare_subtitle_download(
    result: SubtitleDownloadResult,
    working_directory: Path,
    *,
    archive_member: str | None = None,
) -> PreparedSubtitleDownload:
    suffix = Path(result.file_name).suffix.casefold()
    if suffix != ".zip":
        if archive_member is not None:
            raise InvalidInputError("Archive member selection requires a ZIP download")
        return PreparedSubtitleDownload(result=result, archive_member=None)

    try:
        working_directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InvalidInputError(
            f"Cannot create subtitle download directory: {working_directory}"
        ) from error
    archive_path = write_subtitle_download(result, working_directory / result.file_name)
    inspection = inspect_subtitle_archive(archive_path)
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
    try:
        content = Path(extracted.output_path).read_bytes()
    except OSError as error:
        raise InvalidInputError(
            f"Cannot read selected subtitle archive member: {selected.path}"
        ) from error
    prepared = result.model_copy(
        update={
            "file_name": Path(selected.path).name,
            "media_type": DOWNLOAD_MEDIA_TYPES[selected.suffix],
            "content": content,
        }
    )
    return PreparedSubtitleDownload(result=prepared, archive_member=selected.path)


def write_subtitle_download(
    result: SubtitleDownloadResult,
    output: Path,
    *,
    overwrite: bool = False,
) -> Path:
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
        staged.write_bytes(result.content)
        _validate_staged_download(staged)
        promote_outputs(((staged, target),), overwrite=overwrite)
    except OSError as error:
        raise InvalidInputError(f"Cannot write downloaded subtitle: {target}") from error
    finally:
        staged.unlink(missing_ok=True)
    return target


def _validate_staged_download(path: Path) -> None:
    suffix = path.suffix.casefold()
    if suffix == ".zip":
        inspect_subtitle_archive(path)
        return
    if suffix not in PARSEABLE_DOWNLOAD_SUFFIXES:
        return
    document = read_subtitle(path)
    if not document.cues:
        raise InvalidInputError("Downloaded subtitle contains no cues")
