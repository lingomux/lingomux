from pathlib import Path

from lingomux.ocr import (
    BitmapCueImage,
    BitmapSubtitleCodec,
    TesseractInstallation,
    recognize_bitmap_cues,
)
from lingomux.ocr.tsv import TesseractOcrResult


def test_recognize_bitmap_cues_rejects_low_confidence_text() -> None:
    images = [
        BitmapCueImage(
            path=Path("one.png"),
            start_us=0,
            end_us=1_000_000,
            stream_index=2,
            width=1920,
            height=1080,
        ),
        BitmapCueImage(
            path=Path("two.png"),
            start_us=2_000_000,
            end_us=3_000_000,
            stream_index=2,
            width=1920,
            height=1080,
        ),
    ]

    def recognizer(image: Path, **kwargs: object) -> TesseractOcrResult:
        return TesseractOcrResult(
            text="Hello" if image.name == "one.png" else "Noise",
            confidence=0.9 if image.name == "one.png" else 0.1,
            word_count=1,
        )

    report = recognize_bitmap_cues(
        images,
        codec=BitmapSubtitleCodec.PGS,
        installation=TesseractInstallation(
            executable=Path("tesseract"),
            version="5.5.2",
            languages=("eng",),
        ),
        language="eng",
        minimum_confidence=0.5,
        recognizer=recognizer,
    )

    assert [cue.text for cue in report.cues] == ["Hello"]
    assert report.rejected_count == 1
