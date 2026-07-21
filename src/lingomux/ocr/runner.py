from __future__ import annotations

import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.media import probe_media
from lingomux.ocr.document import merge_duplicate_ocr_cues, ocr_report_to_document
from lingomux.ocr.languages import tesseract_language_code
from lingomux.ocr.models import BitmapCueImage, BitmapOcrReport, BitmapSubtitleCodec
from lingomux.ocr.pipeline import recognize_bitmap_cues
from lingomux.ocr.png import read_png_dimensions
from lingomux.ocr.preprocess import OcrPreprocessSettings, preprocess_ocr_image
from lingomux.ocr.render import render_bitmap_cues
from lingomux.ocr.selection import select_bitmap_subtitle_stream
from lingomux.ocr.tesseract import inspect_tesseract
from lingomux.subtitles import write_srt


class BitmapOcrTranscriptionReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: Path
    stream_index: int = Field(ge=0)
    codec: BitmapSubtitleCodec
    language: str = Field(min_length=2)
    ocr_language: str = Field(min_length=3)
    cue_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    tesseract_version: str = Field(min_length=1)
    result: BitmapOcrReport


def transcribe_bitmap_subtitles(
    media: Path,
    *,
    output: Path,
    language: str,
    stream_index: int | None = None,
    ocr_language: str | None = None,
    tesseract: Path | None = None,
    minimum_confidence: float = 0.35,
    page_segmentation_mode: int = 6,
    preprocess: bool = True,
    preprocess_settings: OcrPreprocessSettings | None = None,
    overwrite: bool = False,
) -> BitmapOcrTranscriptionReport:
    source = media.resolve()
    report = probe_media(source)
    stream = select_bitmap_subtitle_stream(
        report,
        stream_index=stream_index,
        language=None if stream_index is not None else language,
    )
    codec = BitmapSubtitleCodec(stream.codec.casefold())
    model_language = ocr_language or tesseract_language_code(language)
    installation = inspect_tesseract(tesseract)
    installation.require_language(model_language)
    with tempfile.TemporaryDirectory(prefix="lingomux-ocr-") as work:
        workspace = Path(work)
        images = render_bitmap_cues(
            source,
            workspace / "rendered",
            stream_index=stream.index,
        )
        prepared = (
            _preprocess_images(images, workspace, preprocess_settings) if preprocess else images
        )
        result = recognize_bitmap_cues(
            prepared,
            codec=codec,
            installation=installation,
            language=model_language,
            minimum_confidence=minimum_confidence,
            page_segmentation_mode=page_segmentation_mode,
        )
        document = merge_duplicate_ocr_cues(ocr_report_to_document(result, language=language))
        written = write_srt(document, output, overwrite=overwrite, inputs=(source,))
    return BitmapOcrTranscriptionReport(
        output=written,
        stream_index=stream.index,
        codec=codec,
        language=document.language,
        ocr_language=model_language,
        cue_count=len(document.cues),
        rejected_count=result.rejected_count,
        tesseract_version=installation.version,
        result=result,
    )


def _preprocess_images(
    images: tuple[BitmapCueImage, ...],
    workspace: Path,
    settings: OcrPreprocessSettings | None,
) -> tuple[BitmapCueImage, ...]:
    output_directory = workspace / "prepared"
    output_directory.mkdir()
    prepared: list[BitmapCueImage] = []
    for index, image in enumerate(images, start=1):
        output = preprocess_ocr_image(
            image.path,
            output_directory / f"cue-{index:06d}.png",
            settings=settings,
        )
        width, height = read_png_dimensions(output)
        prepared.append(image.model_copy(update={"path": output, "width": width, "height": height}))
    return tuple(prepared)
