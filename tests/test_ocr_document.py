from pathlib import Path

from lingomux.ocr import (
    BitmapOcrReport,
    BitmapSubtitleCodec,
    OcrCue,
    clean_ocr_text,
    merge_duplicate_ocr_cues,
    ocr_report_to_document,
)
from lingomux.subtitles import SubtitleCue, TimedDocument


def test_ocr_report_converts_to_timed_document() -> None:
    report = BitmapOcrReport(
        codec=BitmapSubtitleCodec.PGS,
        language="fas",
        stream_index=2,
        image_count=1,
        recognized_count=1,
        rejected_count=0,
        cues=(
            OcrCue(
                start_us=1_000_000,
                end_us=2_000_000,
                text="  \u0633\u0644\u0627\u0645   \u062f\u0646\u06cc\u0627  ",
                confidence=0.9,
                source_image=Path("cue.png"),
            ),
        ),
    )

    document = ocr_report_to_document(report, language="fa")

    assert document.language == "fa"
    assert document.cues[0].id == "ocr-000001"
    assert document.cues[0].text == "\u0633\u0644\u0627\u0645 \u062f\u0646\u06cc\u0627"


def test_clean_ocr_text_removes_blank_lines() -> None:
    assert clean_ocr_text("One\n \nTwo") == "One\nTwo"


def test_merge_duplicate_ocr_cues_extends_display_time() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Hello"),
            SubtitleCue(id="2", start_us=1_100_000, end_us=2_000_000, text="hello"),
        ],
    )

    merged = merge_duplicate_ocr_cues(document)

    assert len(merged.cues) == 1
    assert merged.cues[0].end_us == 2_000_000
