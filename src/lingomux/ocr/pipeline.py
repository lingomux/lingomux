from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from lingomux.errors import InvalidInputError
from lingomux.ocr.models import (
    BitmapCueImage,
    BitmapOcrReport,
    BitmapSubtitleCodec,
    OcrCue,
)
from lingomux.ocr.tesseract import (
    TesseractInstallation,
    recognize_subtitle_image,
)
from lingomux.ocr.tsv import TesseractOcrResult


class ImageRecognizer(Protocol):
    def __call__(
        self,
        image: Path,
        *,
        installation: TesseractInstallation,
        language: str,
        page_segmentation_mode: int,
        timeout_seconds: float,
    ) -> TesseractOcrResult: ...


def recognize_bitmap_cues(
    images: Sequence[BitmapCueImage],
    *,
    codec: BitmapSubtitleCodec,
    installation: TesseractInstallation,
    language: str,
    minimum_confidence: float = 0.35,
    page_segmentation_mode: int = 6,
    timeout_seconds: float = 60,
    recognizer: ImageRecognizer = recognize_subtitle_image,
) -> BitmapOcrReport:
    if not 0 <= minimum_confidence <= 1:
        raise InvalidInputError("Minimum OCR confidence must be from 0 to 1")
    stream_indexes = {image.stream_index for image in images}
    if len(stream_indexes) > 1:
        raise InvalidInputError("OCR images must come from one subtitle stream")
    ordered = sorted(images, key=lambda image: (image.start_us, image.end_us, image.path.name))
    if list(images) != ordered:
        raise InvalidInputError("OCR images must be ordered by cue time")
    cues: list[OcrCue] = []
    rejected = 0
    for image in images:
        result = recognizer(
            image.path,
            installation=installation,
            language=language,
            page_segmentation_mode=page_segmentation_mode,
            timeout_seconds=timeout_seconds,
        )
        text = result.text.strip()
        if not text or (result.confidence is not None and result.confidence < minimum_confidence):
            rejected += 1
            continue
        cues.append(
            OcrCue(
                start_us=image.start_us,
                end_us=image.end_us,
                text=text,
                confidence=result.confidence,
                source_image=image.path,
            )
        )
    return BitmapOcrReport(
        codec=codec,
        language=language,
        stream_index=next(iter(stream_indexes), 0),
        image_count=len(images),
        recognized_count=len(cues),
        rejected_count=rejected,
        cues=tuple(cues),
    )
