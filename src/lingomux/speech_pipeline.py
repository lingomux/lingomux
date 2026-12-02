from __future__ import annotations

import math
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.languages import normalize_language_tag, normalize_translation_target
from lingomux.media import mux_subtitle, verify_muxed_media
from lingomux.media.mux import validate_subtitle_title
from lingomux.media.verify import VerificationReport
from lingomux.model_records import ModelRecord, require_model_records, require_selected_model
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)
from lingomux.planning import PipelinePlan, plan_pipeline
from lingomux.progress import PipelineStage, ProgressCallback, ProgressState, emit_progress
from lingomux.stage_journal import StageJournal, StageRecordCallback
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageFailure,
    StageKind,
    StageRecord,
    StageResource,
    StageResourceKind,
    failure_from_exception,
)
from lingomux.subtitles import LintReport, lint_document, read_srt, write_srt
from lingomux.transcription import WhisperTranscriptionReport, transcribe_media_with_whisper
from lingomux.transcription.runner import DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS
from lingomux.translation import (
    TranslationProvider,
    TranslationQualityReport,
    TranslationSettings,
    check_translation_integrity,
    translate_document,
)


class SpeechPipelineResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    media_output: str
    transcription_output: str
    subtitle_output: str
    provider_name: str
    provider_model: str
    whisper_model: str
    models: tuple[ModelRecord, ...]
    plan: PipelinePlan
    transcription: WhisperTranscriptionReport
    translation_quality: TranslationQualityReport
    lint: LintReport
    verification: VerificationReport
    stages: tuple[StageRecord, ...] = ()


def run_speech_subtitle_pipeline(
    media: Path,
    *,
    output: Path,
    transcription_output: Path,
    subtitle_output: Path,
    source_language: str,
    target_language: str,
    title: str,
    provider: TranslationProvider,
    provider_model: str,
    whisper_model: str,
    settings: TranslationSettings,
    model_records: Sequence[ModelRecord],
    audio_stream_index: int | None = None,
    whisper_model_directory: Path | None = None,
    whisper_device: str | None = None,
    whisper_threads: int = 0,
    whisper_initial_prompt: str | None = None,
    allow_whisper_model_download: bool = False,
    whisper_timeout_seconds: float = DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    overwrite: bool = False,
    hash_media_streams: bool = True,
    decode_seconds: float = 5.0,
    default: bool = False,
    forced: bool = False,
    progress_callback: ProgressCallback | None = None,
    stage_callback: StageRecordCallback | None = None,
) -> SpeechPipelineResult:
    journal = StageJournal(stage_callback)
    source_resource = StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
    )
    source_transcription_resource = StageResource(
        resource_id="source-transcription",
        role="source-transcription",
        kind=StageResourceKind.SUBTITLE,
        media_type="application/x-subrip",
    )
    target_subtitle_resource = StageResource(
        resource_id="target-subtitle",
        role="target-subtitle",
        kind=StageResourceKind.SUBTITLE,
        media_type="application/x-subrip",
    )
    staged_media_resource = StageResource(
        resource_id="staged-media",
        role="packaged-media",
        kind=StageResourceKind.MEDIA,
        media_type="video/x-matroska",
    )
    journal.start(StageKind.INSPECT, inputs=[source_resource])
    _emit_stage(progress_callback, PipelineStage.INSPECT, ProgressState.STARTED)
    try:
        normalized_source_language = normalize_language_tag(source_language)
        normalized_target_language = normalize_translation_target(target_language)
        _validate_translation_settings(
            settings,
            source_language=normalized_source_language,
            target_language=normalized_target_language,
        )
        normalized_provider_model = _provider_model_name(provider, provider_model)
        normalized_whisper_model = _model_name(whisper_model, label="Whisper")
        validated_models = require_model_records(
            model_records,
            required_roles=("speech-recognition", "translation"),
        )
        require_selected_model(
            validated_models,
            role="speech-recognition",
            name=normalized_whisper_model,
        )
        require_selected_model(
            validated_models,
            role="translation",
            name=normalized_provider_model,
        )
        normalized_title = validate_subtitle_title(title)
        if not math.isfinite(decode_seconds) or decode_seconds < 0:
            raise InvalidInputError("Decode seconds must be a finite nonnegative number")

        source = media.resolve()
        plan = plan_pipeline(
            source,
            target_language=normalized_target_language,
            source_language=normalized_source_language,
            source_stream_index=None,
        )
        if plan.already_present:
            raise InvalidInputError(
                f"A {plan.target_language} subtitle stream already exists at index "
                f"{plan.source_stream_index}"
            )
        if plan.source_kind != "speech-recognition":
            raise InvalidInputError(
                "Speech transcription requires media without a suitable embedded source subtitle"
            )
        source_identity = file_identity(source)

        media_target = prepare_output(
            output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".mkv",
        )
        transcription_target = prepare_output(
            transcription_output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".srt",
        )
        subtitle_target = prepare_output(
            subtitle_output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".srt",
        )
        _require_unique_outputs(media_target, transcription_target, subtitle_target)
        media_temporary = temporary_sibling(media_target)
        transcription_temporary = temporary_sibling(transcription_target)
        subtitle_temporary = temporary_sibling(subtitle_target)
    except Exception as error:
        failure = failure_from_exception(error)
        journal.fail(failure)
        _emit_stage(
            progress_callback,
            PipelineStage.INSPECT,
            ProgressState.FAILED,
            failure=failure,
        )
        raise
    journal.complete(
        evidence=[
            StageEvidence(
                code="source-plan",
                source="pipeline planner",
                summary="Speech recognition source was selected",
                resource_id="source-media",
                values=[
                    StageEvidenceValue(
                        name="source-language",
                        value=normalized_source_language,
                    ),
                    StageEvidenceValue(
                        name="target-language",
                        value=normalized_target_language,
                    ),
                    StageEvidenceValue(
                        name="model-record-count",
                        value=len(validated_models),
                        unit="models",
                    ),
                ],
            )
        ]
    )
    _emit_stage(progress_callback, PipelineStage.INSPECT, ProgressState.COMPLETED)

    active_stage = PipelineStage.TRANSCRIBE
    journal.start(StageKind.TRANSCRIBE, inputs=[source_resource])
    _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
    try:
        with tempfile.TemporaryDirectory(prefix="lingomux-speech-") as work_directory:
            work = Path(work_directory)
            transcription = transcribe_media_with_whisper(
                source,
                output=work / "transcription.srt",
                language=normalized_source_language,
                audio_stream_index=audio_stream_index,
                model=normalized_whisper_model,
                model_directory=whisper_model_directory,
                device=whisper_device,
                threads=whisper_threads,
                initial_prompt=whisper_initial_prompt,
                allow_model_download=allow_whisper_model_download,
                timeout_seconds=whisper_timeout_seconds,
            )
            _require_source_identity(source, source_identity)
            source_document = read_srt(
                Path(transcription.output),
                language=normalized_source_language,
            )
            source_lint = lint_document(source_document)
            if source_lint.error_count:
                raise InvalidInputError(
                    f"Source transcription has {source_lint.error_count} blocking lint errors"
                )
            _emit_warning_count(
                progress_callback,
                active_stage,
                source_lint.warning_count,
                label="Source transcription checks",
            )
            _emit_stage(
                progress_callback,
                active_stage,
                ProgressState.PROGRESS,
                current=len(source_document.cues),
                total=len(source_document.cues),
            )
            journal.report(
                current=len(source_document.cues),
                total=len(source_document.cues),
                unit="cues",
            )
            journal.complete(
                outputs=[source_transcription_resource],
                evidence=[
                    StageEvidence(
                        code="transcription-check",
                        source="Whisper transcription",
                        summary="Source transcription passed blocking checks",
                        resource_id="source-transcription",
                        values=[
                            StageEvidenceValue(
                                name="model",
                                value=sanitize_external_text(
                                    transcription.model,
                                    limit=2_000,
                                )
                                or "unknown-model",
                            ),
                            StageEvidenceValue(
                                name="device",
                                value=sanitize_external_text(
                                    transcription.device,
                                    limit=2_000,
                                )
                                or "unknown-device",
                            ),
                            StageEvidenceValue(
                                name="audio-stream-index",
                                value=transcription.audio_stream_index,
                            ),
                            StageEvidenceValue(
                                name="cue-count",
                                value=len(source_document.cues),
                                unit="cues",
                            ),
                            StageEvidenceValue(
                                name="warning-count",
                                value=source_lint.warning_count,
                                unit="warnings",
                            ),
                        ],
                    )
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.TRANSLATE
            journal.start(
                StageKind.TRANSLATE,
                inputs=[source_transcription_resource],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            translated = translate_document(source_document, provider, settings)
            _require_source_identity(source, source_identity)
            translation_report = check_translation_integrity(
                source_document,
                translated,
                glossary=settings.glossary,
            )
            if translation_report.error_count:
                raise InvalidInputError(
                    f"Translation integrity failed: {translation_report.error_summary()}"
                )
            _emit_stage(
                progress_callback,
                active_stage,
                ProgressState.PROGRESS,
                current=len(translated.cues),
                total=len(source_document.cues),
            )
            journal.report(
                current=len(translated.cues),
                total=len(source_document.cues),
                unit="cues",
            )
            _emit_warning_count(
                progress_callback,
                active_stage,
                translation_report.warning_count,
                label="Translation checks",
            )
            journal.complete(
                outputs=[target_subtitle_resource],
                evidence=[
                    StageEvidence(
                        code="translation-integrity",
                        source="translation checker",
                        summary="Translated cues retained source identity and timing",
                        resource_id="target-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="provider",
                                value=sanitize_external_text(provider.name, limit=2_000)
                                or "unnamed-provider",
                            ),
                            StageEvidenceValue(
                                name="cue-count",
                                value=len(translated.cues),
                                unit="cues",
                            ),
                            StageEvidenceValue(
                                name="warning-count",
                                value=translation_report.warning_count,
                                unit="warnings",
                            ),
                        ],
                    )
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.LINT
            journal.start(StageKind.LINT, inputs=[target_subtitle_resource])
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            lint_report = lint_document(translated)
            if lint_report.error_count:
                raise InvalidInputError(
                    f"Translated subtitle has {lint_report.error_count} blocking lint errors"
                )
            _emit_warning_count(
                progress_callback,
                active_stage,
                lint_report.warning_count,
                label="Translated subtitle checks",
            )
            journal.complete(
                evidence=[
                    StageEvidence(
                        code="target-subtitle-lint",
                        source="subtitle lint",
                        summary="Translated subtitle passed blocking checks",
                        resource_id="target-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="error-count",
                                value=lint_report.error_count,
                                unit="errors",
                            ),
                            StageEvidenceValue(
                                name="warning-count",
                                value=lint_report.warning_count,
                                unit="warnings",
                            ),
                        ],
                    )
                ]
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.MUX
            journal.start(
                StageKind.PACKAGE,
                inputs=[source_resource, target_subtitle_resource],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            translated_work = write_srt(translated, work / "translated.srt")
            _require_source_identity(source, source_identity)
            mux_subtitle(
                source,
                translated_work,
                output=media_temporary,
                language=normalized_target_language,
                title=normalized_title,
                default=default,
                forced=forced,
            )
            _require_source_identity(source, source_identity)
            journal.complete(
                outputs=[staged_media_resource],
                evidence=[
                    StageEvidence(
                        code="media-package",
                        source="media muxer",
                        summary="Translated subtitle was packaged into Matroska media",
                        resource_id="staged-media",
                    )
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.VERIFY
            journal.start(
                StageKind.VERIFY,
                inputs=[staged_media_resource, target_subtitle_resource],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            verification = verify_muxed_media(
                source,
                media_temporary,
                language=normalized_target_language,
                title=normalized_title,
                expected_subtitle=translated_work,
                default=default,
                forced=forced,
                hash_media=hash_media_streams,
                decode_seconds=decode_seconds,
            )
            _require_source_identity(source, source_identity)
            if not verification.passed:
                detail = "; ".join(issue.message for issue in verification.issues)
                raise InvalidInputError(f"Pipeline verification failed: {detail}")
            journal.complete(
                evidence=[
                    StageEvidence(
                        code="media-verification",
                        source="media verifier",
                        summary="Packaged media passed stream and subtitle checks",
                        resource_id="staged-media",
                        values=[
                            StageEvidenceValue(
                                name="issue-count",
                                value=len(verification.issues),
                                unit="issues",
                            )
                        ],
                    )
                ]
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.PUBLISH
            journal.start(
                StageKind.PUBLISH,
                inputs=[
                    staged_media_resource,
                    source_transcription_resource,
                    target_subtitle_resource,
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            write_srt(source_document, transcription_temporary)
            write_srt(translated, subtitle_temporary)
            _require_source_identity(source, source_identity)
            published_resources = [
                StageResource(
                    resource_id="published-media",
                    role="media-output",
                    kind=StageResourceKind.MEDIA,
                    media_type="video/x-matroska",
                    size_bytes=media_temporary.stat().st_size,
                ),
                StageResource(
                    resource_id="published-transcription",
                    role="transcription-output",
                    kind=StageResourceKind.SUBTITLE,
                    media_type="application/x-subrip",
                    size_bytes=transcription_temporary.stat().st_size,
                ),
                StageResource(
                    resource_id="published-subtitle",
                    role="subtitle-output",
                    kind=StageResourceKind.SUBTITLE,
                    media_type="application/x-subrip",
                    size_bytes=subtitle_temporary.stat().st_size,
                ),
            ]
            promote_outputs(
                (
                    (media_temporary, media_target),
                    (transcription_temporary, transcription_target),
                    (subtitle_temporary, subtitle_target),
                ),
                overwrite=overwrite,
            )
            journal.complete(outputs=published_resources)
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
    except Exception as error:
        failure = failure_from_exception(error)
        if journal.active is not None:
            journal.fail(failure)
        _emit_stage(
            progress_callback,
            active_stage,
            ProgressState.FAILED,
            failure=failure,
        )
        raise
    finally:
        for temporary in (media_temporary, transcription_temporary, subtitle_temporary):
            temporary.unlink(missing_ok=True)

    final_transcription = transcription.model_copy(update={"output": str(transcription_target)})
    return SpeechPipelineResult(
        media_output=str(media_target),
        transcription_output=str(transcription_target),
        subtitle_output=str(subtitle_target),
        provider_name=provider.name,
        provider_model=normalized_provider_model,
        whisper_model=normalized_whisper_model,
        models=validated_models,
        plan=plan,
        transcription=final_transcription,
        translation_quality=translation_report,
        lint=lint_report,
        verification=verification,
        stages=journal.records,
    )


def _validate_translation_settings(
    settings: TranslationSettings,
    *,
    source_language: str,
    target_language: str,
) -> None:
    if normalize_language_tag(settings.source_language) != source_language:
        raise InvalidInputError(
            "Translation settings source language does not match the pipeline source language"
        )
    if normalize_translation_target(settings.target_language) != target_language:
        raise InvalidInputError(
            "Translation settings target language does not match the pipeline target language"
        )


def _model_name(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise InvalidInputError(f"{label} model name cannot be empty")
    return normalized


def _provider_model_name(provider: TranslationProvider, value: str) -> str:
    normalized = _model_name(value, label="Provider")
    configured_model = getattr(provider, "model", None)
    if isinstance(configured_model, str) and configured_model.strip() != normalized:
        raise InvalidInputError(
            "Provider model name does not match the configured translation provider"
        )
    return normalized


def _require_unique_outputs(*outputs: Path) -> None:
    if len(outputs) != len(set(outputs)):
        raise InvalidInputError("Pipeline output paths must be unique")


def _require_source_identity(source: Path, expected: FileIdentity) -> None:
    try:
        current = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Source media changed while the pipeline was running") from error
    if current != expected:
        raise InvalidInputError("Source media changed while the pipeline was running")


def _emit_stage(
    callback: ProgressCallback | None,
    stage: PipelineStage,
    state: ProgressState,
    current: int | None = None,
    total: int | None = None,
    failure: StageFailure | None = None,
) -> None:
    messages = {
        PipelineStage.INSPECT: "Inspect source media",
        PipelineStage.TRANSCRIBE: "Transcribe selected audio",
        PipelineStage.TRANSLATE: "Translate source cues",
        PipelineStage.LINT: "Check translated subtitle",
        PipelineStage.MUX: "Mux translated subtitle",
        PipelineStage.VERIFY: "Verify muxed media",
        PipelineStage.PUBLISH: "Publish output artifacts",
    }
    emit_progress(
        callback,
        stage=stage,
        state=state,
        message=messages[stage],
        current=current,
        total=total,
        failure=failure,
    )


def _emit_warning_count(
    callback: ProgressCallback | None,
    stage: PipelineStage,
    count: int,
    *,
    label: str,
) -> None:
    if count < 1:
        return
    noun = "warning" if count == 1 else "warnings"
    emit_progress(
        callback,
        stage=stage,
        state=ProgressState.WARNING,
        message=f"{label} reported {count} {noun}",
    )
