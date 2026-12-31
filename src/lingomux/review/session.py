from __future__ import annotations

import hashlib
from pathlib import Path

from lingomux.errors import InvalidInputError
from lingomux.languages import is_rtl_language
from lingomux.review.models import ReviewDocument, ReviewSaveRequest, ReviewSaveResult
from lingomux.subtitles import read_subtitle, write_srt


def load_review_document(path: Path, *, language: str = "und") -> ReviewDocument:
    source = path.resolve()
    if not source.is_file():
        raise InvalidInputError(f"Subtitle file does not exist: {source}")
    content = _read_bounded(source)
    return ReviewDocument(
        path=source,
        revision=hashlib.sha256(content).hexdigest(),
        direction="rtl" if is_rtl_language(language) else "ltr",
        document=read_subtitle(source, language=language),
    )


def save_review_document(path: Path, request: ReviewSaveRequest) -> ReviewSaveResult:
    target = path.resolve()
    if target.suffix.casefold() != ".srt":
        raise InvalidInputError("Review editing currently saves SRT files only")
    current = _read_bounded(target)
    current_revision = hashlib.sha256(current).hexdigest()
    if current_revision != request.revision:
        raise InvalidInputError("Subtitle changed on disk; reload before saving")
    write_srt(request.document, target, overwrite=True)
    revision = hashlib.sha256(_read_bounded(target)).hexdigest()
    return ReviewSaveResult(
        path=target,
        revision=revision,
        cue_count=len(request.document.cues),
    )


def _read_bounded(path: Path, *, maximum_bytes: int = 25_000_000) -> bytes:
    try:
        with path.open("rb") as source:
            content = source.read(maximum_bytes + 1)
    except OSError as error:
        raise InvalidInputError(f"Cannot read subtitle file: {path}") from error
    if len(content) > maximum_bytes:
        raise InvalidInputError(f"Subtitle file exceeds {maximum_bytes} bytes")
    return content
