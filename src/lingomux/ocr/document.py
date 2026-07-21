from __future__ import annotations

import unicodedata

from lingomux.ocr.models import BitmapOcrReport
from lingomux.subtitles import SubtitleCue, TimedDocument


def ocr_report_to_document(
    report: BitmapOcrReport,
    *,
    language: str,
) -> TimedDocument:
    cues = [
        SubtitleCue(
            id=f"ocr-{index:06d}",
            start_us=cue.start_us,
            end_us=cue.end_us,
            text=clean_ocr_text(cue.text),
        )
        for index, cue in enumerate(report.cues, start=1)
    ]
    return TimedDocument(language=language, cues=cues)


def clean_ocr_text(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value)
    lines = [" ".join(line.split()) for line in normalized.splitlines()]
    return "\n".join(line for line in lines if line)


def merge_duplicate_ocr_cues(
    document: TimedDocument,
    *,
    maximum_gap_us: int = 150_000,
) -> TimedDocument:
    if maximum_gap_us < 0:
        raise ValueError("OCR duplicate merge gap cannot be negative")
    merged: list[SubtitleCue] = []
    for cue in document.cues:
        prior = merged[-1] if merged else None
        if (
            prior is not None
            and prior.text.casefold() == cue.text.casefold()
            and cue.start_us <= prior.end_us + maximum_gap_us
        ):
            merged[-1] = prior.model_copy(update={"end_us": max(prior.end_us, cue.end_us)})
        else:
            merged.append(cue)
    return TimedDocument(language=document.language, cues=merged)
