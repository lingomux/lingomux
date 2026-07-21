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
