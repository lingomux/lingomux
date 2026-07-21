from __future__ import annotations

from pathlib import Path

from lingomux.acquisition.provider import SubtitleDownloadResult
from lingomux.errors import InvalidInputError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling

SUPPORTED_DOWNLOAD_SUFFIXES = frozenset({".ass", ".srt", ".ssa", ".sub", ".vtt", ".zip"})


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
        promote_outputs(((staged, target),), overwrite=overwrite)
    except OSError as error:
        raise InvalidInputError(f"Cannot write downloaded subtitle: {target}") from error
    finally:
        staged.unlink(missing_ok=True)
    return target
