from pathlib import Path

from lingomux.ocr import (
    BitmapOcrReport,
    BitmapSubtitleCodec,
    OcrCue,
    clean_ocr_text,
    ocr_report_to_document,
)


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
                text="  سلام   دنیا  ",
                confidence=0.9,
                source_image=Path("cue.png"),
            ),
        ),
    )

    document = ocr_report_to_document(report, language="fa")

    assert document.language == "fa"
    assert document.cues[0].id == "ocr-000001"
    assert document.cues[0].text == "سلام دنیا"


def test_clean_ocr_text_removes_blank_lines() -> None:
    assert clean_ocr_text("One\n \nTwo") == "One\nTwo"
