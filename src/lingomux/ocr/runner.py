from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.media import probe_media
from lingomux.model_records import ModelRecord, require_selected_model
from lingomux.ocr.document import merge_duplicate_ocr_cues, ocr_report_to_document
from lingomux.ocr.languages import tesseract_language_code
from lingomux.ocr.models import BitmapCueImage, BitmapOcrReport, BitmapSubtitleCodec
from lingomux.ocr.pipeline import recognize_bitmap_cues
from lingomux.ocr.png import read_png_dimensions
from lingomux.ocr.preprocess import OcrPreprocessSettings, preprocess_ocr_image
from lingomux.ocr.render import render_bitmap_cues
from lingomux.ocr.selection import select_bitmap_subtitle_stream
from lingomux.ocr.tesseract import inspect_tesseract
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)
from lingomux.stage_journal import StageJournal, StageRecordCallback
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageKind,
    StageRecord,
    StageResource,
    StageResourceKind,
    failure_from_exception,
)
from lingomux.subtitles import lint_document, write_srt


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
    models: tuple[ModelRecord, ...]
    result: BitmapOcrReport
    stages: tuple[StageRecord, ...] = ()


def transcribe_bitmap_subtitles(
    media: Path,
    *,
    output: Path,
    language: str,
    stream_index: int | None = None,
    ocr_language: str | None = None,
    model_records: Sequence[ModelRecord] = (),
    tesseract: Path | None = None,
    minimum_confidence: float = 0.35,
    page_segmentation_mode: int = 6,
    preprocess: bool = True,
    preprocess_settings: OcrPreprocessSettings | None = None,
    overwrite: bool = False,
    stage_callback: StageRecordCallback | None = None,
) -> BitmapOcrTranscriptionReport:
    journal = StageJournal(stage_callback)
    source_resource = StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
    )
    image_resource = StageResource(
        resource_id="bitmap-images",
        role="rendered-cues",
        kind=StageResourceKind.IMAGE,
        media_type="image/png",
    )
    ocr_resource = StageResource(
        resource_id="ocr-subtitle",
        role="recognized-subtitle",
        kind=StageResourceKind.SUBTITLE,
        media_type="application/x-subrip",
    )
    journal.start(StageKind.INSPECT, inputs=[source_resource])
    try:
        source = media.resolve()
        source_identity = file_identity(source)
        media_report = probe_media(source)
        stream = select_bitmap_subtitle_stream(
            media_report,
            stream_index=stream_index,
            language=None if stream_index is not None else language,
        )
        codec = BitmapSubtitleCodec(stream.codec.casefold())
        model_language = ocr_language or tesseract_language_code(language)
        model_record = require_selected_model(
            model_records,
            role="ocr",
            name=model_language,
        )
        installation = inspect_tesseract(tesseract)
        installation.require_language(model_language)
        target = prepare_output(
            output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".srt",
        )
        staged_target = temporary_sibling(target)
    except Exception as error:
        journal.fail(failure_from_exception(error))
        raise
    journal.complete(
        evidence=[
            StageEvidence(
                code="bitmap-stream-selection",
                source="media inspection",
                summary="A bitmap subtitle stream and OCR installation were selected",
                resource_id="source-media",
                values=[
                    StageEvidenceValue(name="stream-index", value=stream.index),
                    StageEvidenceValue(name="codec", value=codec.value),
                    StageEvidenceValue(
                        name="ocr-language",
                        value=sanitize_external_text(model_language, limit=2_000)
                        or "unknown-language",
                    ),
                    StageEvidenceValue(
                        name="tesseract-version",
                        value=sanitize_external_text(installation.version, limit=2_000)
                        or "unknown-version",
                    ),
                    StageEvidenceValue(
                        name="model-revision",
                        value=model_record.revision,
                    ),
                    StageEvidenceValue(
                        name="model-sha256",
                        value=model_record.sha256,
                    ),
                    StageEvidenceValue(
                        name="model-license",
                        value=model_record.license,
                    ),
                ],
            )
        ]
    )

    active_stage = StageKind.EXTRACT
    journal.start(active_stage, inputs=[source_resource])
    try:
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
            _require_source_identity(source, source_identity)
            if prepared:
                journal.report(
                    current=len(prepared),
                    total=len(prepared),
                    unit="images",
                )
            journal.complete(
                outputs=[image_resource],
                evidence=[
                    StageEvidence(
                        code="bitmap-render",
                        source="bitmap renderer",
                        summary="Bitmap subtitle events were rendered for OCR",
                        resource_id="bitmap-images",
                        values=[
                            StageEvidenceValue(
                                name="image-count",
                                value=len(prepared),
                                unit="images",
                            ),
                            StageEvidenceValue(name="preprocessed", value=preprocess),
                        ],
                    )
                ],
            )

            active_stage = StageKind.TRANSCRIBE
            journal.start(active_stage, inputs=[image_resource])
            result = recognize_bitmap_cues(
                prepared,
                codec=codec,
                installation=installation,
                language=model_language,
                minimum_confidence=minimum_confidence,
                page_segmentation_mode=page_segmentation_mode,
            )
            _require_source_identity(source, source_identity)
            document = merge_duplicate_ocr_cues(ocr_report_to_document(result, language=language))
            if result.image_count:
                journal.report(
                    current=result.image_count,
                    total=result.image_count,
                    unit="images",
                )
            journal.complete(
                outputs=[ocr_resource],
                evidence=[
                    StageEvidence(
                        code="ocr-recognition",
                        source="Tesseract OCR",
                        summary="Rendered subtitle images were converted to timed text",
                        resource_id="ocr-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="recognized-count",
                                value=result.recognized_count,
                                unit="cues",
                            ),
                            StageEvidenceValue(
                                name="rejected-count",
                                value=result.rejected_count,
                                unit="images",
                            ),
                            StageEvidenceValue(
                                name="cue-count",
                                value=len(document.cues),
                                unit="cues",
                            ),
                        ],
                    )
                ],
            )

            active_stage = StageKind.LINT
            journal.start(active_stage, inputs=[ocr_resource])
            lint = lint_document(document)
            if lint.error_count:
                raise InvalidInputError(f"OCR subtitle has {lint.error_count} blocking lint errors")
            journal.complete(
                evidence=[
                    StageEvidence(
                        code="ocr-subtitle-lint",
                        source="subtitle lint",
                        summary="OCR subtitle passed blocking checks",
                        resource_id="ocr-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="error-count",
                                value=lint.error_count,
                                unit="errors",
                            ),
                            StageEvidenceValue(
                                name="warning-count",
                                value=lint.warning_count,
                                unit="warnings",
                            ),
                        ],
                    )
                ]
            )

            active_stage = StageKind.PUBLISH
            journal.start(active_stage, inputs=[ocr_resource])
            write_srt(document, staged_target, inputs=(source,))
            _require_source_identity(source, source_identity)
            published_resource = StageResource(
                resource_id="published-subtitle",
                role="subtitle-output",
                kind=StageResourceKind.SUBTITLE,
                media_type="application/x-subrip",
                size_bytes=staged_target.stat().st_size,
            )
            promote_outputs(((staged_target, target),), overwrite=overwrite)
            journal.complete(outputs=[published_resource])
    except Exception as error:
        if journal.active is not None:
            journal.fail(failure_from_exception(error))
        raise
    finally:
        staged_target.unlink(missing_ok=True)

    return BitmapOcrTranscriptionReport(
        output=target,
        stream_index=stream.index,
        codec=codec,
        language=document.language,
        ocr_language=model_language,
        cue_count=len(document.cues),
        rejected_count=result.rejected_count,
        tesseract_version=installation.version,
        models=(model_record,),
        result=result,
        stages=journal.records,
    )


def _require_source_identity(source: Path, expected: FileIdentity) -> None:
    try:
        current = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Source media changed during bitmap OCR") from error
    if current != expected:
        raise InvalidInputError("Source media changed during bitmap OCR")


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
