from pathlib import Path

import pytest
from pydantic import ValidationError

from lingomux.ocr import BitmapCueImage, BitmapOcrReport, BitmapSubtitleCodec, OcrCue


def test_bitmap_ocr_report_balances_counts() -> None:
    cue = OcrCue(
        start_us=0,
        end_us=1_000_000,
        text="Hello",
        confidence=0.9,
        source_image=Path("cue.png"),
    )
    report = BitmapOcrReport(
        codec=BitmapSubtitleCodec.PGS,
        language="eng",
        stream_index=2,
        image_count=2,
        recognized_count=1,
        rejected_count=1,
        cues=(cue,),
    )

    assert report.cues == (cue,)


def test_bitmap_cue_image_rejects_reversed_time() -> None:
    with pytest.raises(ValidationError, match="must end after"):
        BitmapCueImage(
            path=Path("cue.png"),
            start_us=2,
            end_us=1,
            stream_index=2,
            width=1920,
            height=1080,
        )
