from __future__ import annotations

import math
import platform
import secrets
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from lingomux import __version__
from lingomux.doctor import collect_tool_status
from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.job_state import (
    JobCheckpoint,
    checkpoint_artifact,
    checkpoint_source,
    job_configuration_sha256,
    read_job_checkpoint,
    validate_checkpoint_artifact,
    validate_checkpoint_source,
    write_job_checkpoint,
)
from lingomux.languages import normalize_language_tag, normalize_translation_target
from lingomux.manifest import (
    ArtifactRecord,
    JobManifest,
    JobStatus,
    ManifestPathMode,
    artifact_record,
    glossary_sha256,
    new_manifest_timestamp,
    tool_record,
    write_job_manifest,
)
from lingomux.media import extract_subtitle, mux_subtitle, verify_muxed_media
from lingomux.media.mux import validate_subtitle_title
from lingomux.media.verify import VerificationReport
from lingomux.model_records import ModelRecord, require_selected_model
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
    StageState,
    failure_from_exception,
)
from lingomux.subtitles import LintReport, lint_document, read_srt, write_srt
from lingomux.translation import (
    TranslationProvider,
    TranslationQualityReport,
    TranslationSettings,
    check_translation_integrity,
    provider_contract_versions,
    translate_document,
)


class PipelineResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    media_output: str
    subtitle_output: str
    manifest_output: str
    plan: PipelinePlan
    translation_quality: TranslationQualityReport
    lint: LintReport
    verification: VerificationReport
    models: tuple[ModelRecord, ...]
    resumed: bool = False
    stages: tuple[StageRecord, ...] = ()


class _CheckpointResults(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"] = "1"
    translation_quality: TranslationQualityReport
    lint: LintReport
    verification: VerificationReport


def run_embedded_subtitle_pipeline(
    media: Path,
    *,
    output: Path,
    subtitle_output: Path,
    manifest_output: Path,
    source_language: str,
    target_language: str,
    title: str,
    provider: TranslationProvider,
    model_name: str,
    settings: TranslationSettings,
    model_records: Sequence[ModelRecord] = (),
    checkpoint_output: Path | None = None,
    overwrite: bool = False,
    hash_media_streams: bool = True,
    hash_artifacts: bool = True,
    decode_seconds: float = 5.0,
    default: bool = False,
    forced: bool = False,
    source_stream_index: int | None = None,
    manifest_path_privacy: ManifestPathMode = ManifestPathMode.ABSOLUTE,
    manifest_path_salt: bytes | None = None,
    progress_callback: ProgressCallback | None = None,
    stage_callback: StageRecordCallback | None = None,
) -> PipelineResult:
    selected_models: tuple[ModelRecord, ...] = ()
    normalized_path_privacy: ManifestPathMode | None = None
    path_salt: bytes | None = None
    journal = StageJournal(stage_callback)
    source_resource = StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
    )
    source_subtitle_resource = StageResource(
        resource_id="source-subtitle",
        role="source-subtitle",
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
    journal.start(StageKind.INSPECT, inputs=[source_resource], device="host")
    _emit_stage(progress_callback, PipelineStage.INSPECT, ProgressState.STARTED)
    try:
        if not math.isfinite(decode_seconds) or decode_seconds < 0:
            raise InvalidInputError("Decode seconds must be a finite nonnegative number")
        normalized_source_language = normalize_language_tag(source_language)
        normalized_target_language = normalize_translation_target(target_language)
        settings_source_language = normalize_language_tag(settings.source_language)
        settings_target_language = normalize_translation_target(settings.target_language)
        if settings_source_language != normalized_source_language:
            raise InvalidInputError(
                "Translation settings source language does not match the pipeline source language"
            )
        if settings_target_language != normalized_target_language:
            raise InvalidInputError(
                "Translation settings target language does not match the pipeline target language"
            )
        normalized_title = validate_subtitle_title(title)
        try:
            normalized_path_privacy = ManifestPathMode(manifest_path_privacy)
        except ValueError as error:
            raise InvalidInputError(
                f"Unknown manifest path privacy mode: {manifest_path_privacy}"
            ) from error
        path_salt = _manifest_path_salt(normalized_path_privacy, manifest_path_salt)
        prompt_version, response_schema_version = provider_contract_versions(provider)
        glossary_digest = glossary_sha256(settings.glossary)
        normalized_model_name = model_name.strip()
        if not normalized_model_name:
            raise InvalidInputError("Translation model name cannot be empty")
        configured_model = getattr(provider, "model", None)
        if isinstance(configured_model, str) and configured_model.strip() != normalized_model_name:
            raise InvalidInputError("Translation model name does not match the configured provider")
        model_record = require_selected_model(
            model_records,
            role="translation",
            name=normalized_model_name,
        )
        selected_models = (model_record,)

        source = media.resolve()
        plan = plan_pipeline(
            source,
            target_language=normalized_target_language,
            source_language=normalized_source_language,
            source_stream_index=source_stream_index,
        )
        if plan.already_present:
            raise InvalidInputError(
                f"A {plan.target_language} subtitle stream already exists at index "
                f"{plan.source_stream_index}"
            )
        if plan.source_kind != "embedded-text" or plan.source_stream_index is None:
            raise InvalidInputError(
                "The current run command requires an embedded text subtitle in the source language"
            )
        if not plan.ready_to_run:
            planned_step = next(step for step in plan.steps if step.status == "planned")
            raise InvalidInputError(f"Pipeline plan is not runnable: {planned_step.detail}")
        source_identity = file_identity(source)

        media_target = prepare_output(
            output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".mkv",
        )
        subtitle_target = prepare_output(
            subtitle_output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".srt",
        )
        checkpoint_target = prepare_output(
            checkpoint_output or output.with_suffix(".lingomux.state.json"),
            inputs=(source, media_target, subtitle_target),
            overwrite=True,
            suffix=".json",
        )
        configuration_sha256 = _pipeline_configuration_sha256(
            source_language=normalized_source_language,
            target_language=normalized_target_language,
            source_stream_index=plan.source_stream_index,
            title=normalized_title,
            provider=provider,
            model=model_record,
            prompt_version=prompt_version,
            response_schema_version=response_schema_version,
            settings=settings,
            hash_media_streams=hash_media_streams,
            hash_artifacts=hash_artifacts,
            decode_seconds=decode_seconds,
            default=default,
            forced=forced,
            path_privacy=normalized_path_privacy,
        )
        resume_checkpoint, resumed_artifacts = _load_pipeline_checkpoint(
            checkpoint_target,
            configuration_sha256=configuration_sha256,
            source=source,
            models=selected_models,
            media_target=media_target,
            subtitle_target=subtitle_target,
        )
        resume_manifest_identity: FileIdentity | None = None
        if resume_checkpoint is not None and manifest_output.resolve().is_file() and not overwrite:
            _validate_resume_failure_manifest(manifest_output, resume_checkpoint)
            resume_manifest_identity = file_identity(manifest_output.resolve())
        manifest_target = prepare_output(
            manifest_output,
            inputs=(source,),
            overwrite=overwrite or resume_checkpoint is not None,
            suffix=".json",
        )
        _require_unique_pipeline_paths(
            source,
            media_target,
            subtitle_target,
            manifest_target,
            checkpoint_target,
            *resumed_artifacts.values(),
        )
        if resume_checkpoint is None:
            media_temporary = temporary_sibling(media_target)
            subtitle_temporary = temporary_sibling(subtitle_target)
            checkpoint_results_temporary = temporary_sibling(
                checkpoint_target.with_name(f"{checkpoint_target.stem}.results.json")
            )
        else:
            media_temporary = resumed_artifacts["packaged-media"]
            subtitle_temporary = resumed_artifacts["target-subtitle"]
            checkpoint_results_temporary = resumed_artifacts["stage-results"]
        manifest_temporary = temporary_sibling(manifest_target)
        verification: VerificationReport
        lint_report: LintReport
        translation_report: TranslationQualityReport
    except Exception as error:
        failure = failure_from_exception(error)
        journal.fail(failure)
        _write_failure_job_manifest(
            manifest_output,
            failure=failure,
            stages=journal.records,
            source=media,
            path_mode=normalized_path_privacy or ManifestPathMode.RELATIVE,
            path_salt=path_salt,
            models=selected_models,
            forbidden_paths=[media],
        )
        _emit_stage(
            progress_callback,
            PipelineStage.INSPECT,
            ProgressState.FAILED,
            failure=failure,
        )
        raise
    assert normalized_path_privacy is not None
    journal.complete(
        evidence=[
            StageEvidence(
                code="source-plan",
                source="pipeline planner",
                summary="Embedded text subtitle source was selected",
                resource_id="source-media",
                values=[
                    StageEvidenceValue(
                        name="source-stream-index",
                        value=plan.source_stream_index,
                    ),
                    StageEvidenceValue(
                        name="source-language",
                        value=normalized_source_language,
                    ),
                    StageEvidenceValue(
                        name="target-language",
                        value=normalized_target_language,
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
                    StageEvidenceValue(
                        name="lingomux-version",
                        value=__version__,
                    ),
                    StageEvidenceValue(
                        name="python-version",
                        value=platform.python_version(),
                    ),
                    StageEvidenceValue(
                        name="operating-system",
                        value=f"{platform.system()} {platform.release()}",
                    ),
                ],
            )
        ]
    )
    _emit_stage(progress_callback, PipelineStage.INSPECT, ProgressState.COMPLETED)

    if resume_checkpoint is not None:
        return _resume_verified_pipeline(
            checkpoint=resume_checkpoint,
            source=source,
            source_identity=source_identity,
            media_target=media_target,
            subtitle_target=subtitle_target,
            manifest_target=manifest_target,
            checkpoint_target=checkpoint_target,
            media_checkpoint=media_temporary,
            subtitle_checkpoint=subtitle_temporary,
            results_checkpoint=checkpoint_results_temporary,
            manifest_temporary=manifest_temporary,
            plan=plan,
            target_language=normalized_target_language,
            path_privacy=normalized_path_privacy,
            path_salt=path_salt,
            hash_artifacts=hash_artifacts,
            models=selected_models,
            inspect_record=journal.records[-1],
            target_subtitle_resource=target_subtitle_resource,
            staged_media_resource=staged_media_resource,
            progress_callback=progress_callback,
            stage_callback=stage_callback,
            resume_manifest_identity=resume_manifest_identity,
            overwrite=overwrite,
        )

    active_stage = PipelineStage.EXTRACT
    journal.start(StageKind.EXTRACT, inputs=[source_resource], device="ffmpeg")
    _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
    try:
        with tempfile.TemporaryDirectory(prefix="lingomux-") as work_directory:
            work = Path(work_directory)
            extracted = extract_subtitle(
                source,
                stream_index=plan.source_stream_index,
                output=work / "source.srt",
            )
            _require_unchanged_source(source, source_identity)
            source_document = read_srt(extracted, language=normalized_source_language)
            source_lint = lint_document(source_document)
            if source_lint.error_count:
                raise InvalidInputError(
                    f"Source subtitle has {source_lint.error_count} blocking lint errors"
                )
            _emit_warning_count(
                progress_callback,
                active_stage,
                source_lint.warning_count,
                label="Source subtitle checks",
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
                outputs=[source_subtitle_resource],
                evidence=[
                    StageEvidence(
                        code="source-subtitle-check",
                        source="subtitle lint",
                        summary="Extracted source subtitle passed blocking checks",
                        resource_id="source-subtitle",
                        values=[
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
                inputs=[source_subtitle_resource],
                device="translation-provider",
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            translated = translate_document(source_document, provider, settings)
            _require_unchanged_source(source, source_identity)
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
            translation_values = [
                StageEvidenceValue(
                    name="provider",
                    value=sanitize_external_text(provider.name, limit=2_000) or "unnamed-provider",
                ),
                StageEvidenceValue(
                    name="prompt-version",
                    value=prompt_version,
                ),
                StageEvidenceValue(
                    name="response-schema-version",
                    value=response_schema_version,
                ),
                StageEvidenceValue(
                    name="dialogue-register",
                    value=settings.dialogue_register,
                ),
                StageEvidenceValue(
                    name="max-batch-cues",
                    value=settings.max_batch_cues,
                    unit="cues",
                ),
                StageEvidenceValue(
                    name="max-batch-characters",
                    value=settings.max_batch_characters,
                    unit="characters",
                ),
                StageEvidenceValue(
                    name="max-batch-bytes",
                    value=settings.max_batch_bytes,
                    unit="bytes",
                ),
                StageEvidenceValue(
                    name="context-cues",
                    value=settings.context_cues,
                    unit="cues",
                ),
                StageEvidenceValue(
                    name="scene-gap-us",
                    value=settings.scene_gap_us,
                    unit="microseconds",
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
            ]
            if glossary_digest is not None:
                translation_values.append(
                    StageEvidenceValue(
                        name="glossary-sha256",
                        value=glossary_digest,
                    )
                )
            journal.complete(
                outputs=[target_subtitle_resource],
                evidence=[
                    StageEvidence(
                        code="translation-integrity",
                        source="translation checker",
                        summary="Translated cues retained source identity and timing",
                        resource_id="target-subtitle",
                        values=translation_values,
                    )
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.LINT
            journal.start(StageKind.LINT, inputs=[target_subtitle_resource], device="host")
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
                device="ffmpeg",
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            translated_temporary = write_srt(translated, work / "translated.srt")
            _require_unchanged_source(source, source_identity)
            mux_subtitle(
                source,
                translated_temporary,
                output=media_temporary,
                language=normalized_target_language,
                title=normalized_title,
                default=default,
                forced=forced,
            )
            _require_unchanged_source(source, source_identity)
            journal.complete(
                outputs=[staged_media_resource],
                evidence=[
                    StageEvidence(
                        code="media-package",
                        source="media muxer",
                        summary="Translated subtitle was packaged into Matroska media",
                        resource_id="staged-media",
                        values=[
                            StageEvidenceValue(
                                name="subtitle-title",
                                value=normalized_title,
                            ),
                            StageEvidenceValue(
                                name="subtitle-default",
                                value=default,
                            ),
                            StageEvidenceValue(
                                name="subtitle-forced",
                                value=forced,
                            ),
                        ],
                    )
                ],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.VERIFY
            journal.start(
                StageKind.VERIFY,
                inputs=[staged_media_resource, target_subtitle_resource],
                device="ffmpeg",
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            verification = verify_muxed_media(
                source,
                media_temporary,
                language=normalized_target_language,
                title=normalized_title,
                expected_subtitle=translated_temporary,
                default=default,
                forced=forced,
                hash_media=hash_media_streams,
                decode_seconds=decode_seconds,
            )
            _require_unchanged_source(source, source_identity)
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
                            ),
                            StageEvidenceValue(
                                name="hash-media-streams",
                                value=hash_media_streams,
                            ),
                            StageEvidenceValue(
                                name="decode-seconds",
                                value=decode_seconds,
                                unit="seconds",
                            ),
                        ],
                    )
                ]
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            write_srt(translated, subtitle_temporary)
            _write_checkpoint_results(
                _CheckpointResults(
                    translation_quality=translation_report,
                    lint=lint_report,
                    verification=verification,
                ),
                checkpoint_results_temporary,
            )
            checkpoint = JobCheckpoint(
                operation="embedded-subtitle-pipeline",
                configuration_sha256=configuration_sha256,
                source=checkpoint_source(source),
                artifacts=[
                    checkpoint_artifact(media_temporary, role="packaged-media"),
                    checkpoint_artifact(subtitle_temporary, role="target-subtitle"),
                    checkpoint_artifact(
                        checkpoint_results_temporary,
                        role="stage-results",
                    ),
                ],
                models=selected_models,
                stages=journal.records,
            )
            write_job_checkpoint(checkpoint, checkpoint_target)
            active_stage = PipelineStage.PUBLISH
            journal.start(
                StageKind.PUBLISH,
                inputs=[staged_media_resource, target_subtitle_resource],
                device="filesystem",
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            source_record = artifact_record(
                source,
                role="source-media",
                include_hash=hash_artifacts,
                path_mode=normalized_path_privacy,
                path_salt=path_salt,
            )
            _require_unchanged_source(source, source_identity)

            output_records = [
                artifact_record(
                    media_temporary,
                    role="media-output",
                    include_hash=hash_artifacts,
                    recorded_path=media_target,
                    path_mode=normalized_path_privacy,
                    path_salt=path_salt,
                ),
                artifact_record(
                    subtitle_temporary,
                    role="subtitle-output",
                    include_hash=hash_artifacts,
                    recorded_path=subtitle_target,
                    path_mode=normalized_path_privacy,
                    path_salt=path_salt,
                ),
            ]
            published_resources = [
                StageResource(
                    resource_id="published-media",
                    role="media-output",
                    kind=StageResourceKind.MEDIA,
                    media_type="video/x-matroska",
                    size_bytes=media_temporary.stat().st_size,
                ),
                StageResource(
                    resource_id="published-subtitle",
                    role="subtitle-output",
                    kind=StageResourceKind.SUBTITLE,
                    media_type="application/x-subrip",
                    size_bytes=subtitle_temporary.stat().st_size,
                ),
                StageResource(
                    resource_id="published-manifest",
                    role="manifest-output",
                    kind=StageResourceKind.MANIFEST,
                    media_type="application/json",
                ),
            ]
            active_publish = journal.active
            if active_publish is None:
                raise RuntimeError("Publish stage is not active")
            completed_publish = StageRecord(
                stage=active_publish.stage,
                attempt=active_publish.attempt,
                state=StageState.COMPLETED,
                inputs=active_publish.inputs,
                outputs=published_resources,
                evidence=(*active_publish.evidence, journal.measure_active()),
                progress=active_publish.progress,
            )
            manifest = JobManifest(
                created_at=new_manifest_timestamp(),
                operation="embedded-subtitle-pipeline",
                status=JobStatus.COMPLETE,
                path_privacy_mode=normalized_path_privacy,
                inputs=[source_record],
                outputs=output_records,
                tools=[tool_record(status) for status in collect_tool_status()],
                models=selected_models,
                stages=(*journal.records[:-1], completed_publish),
                verification=verification,
            )
            write_job_manifest(manifest, manifest_temporary)
            _require_unchanged_source(source, source_identity)
            promote_outputs(
                (
                    (media_temporary, media_target),
                    (subtitle_temporary, subtitle_target),
                    (manifest_temporary, manifest_target),
                ),
                overwrite=overwrite,
            )
            _remove_checkpoint_files(checkpoint_target, checkpoint_results_temporary)
            journal.complete(outputs=published_resources)
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
    except Exception as error:
        failure = failure_from_exception(error)
        if journal.active is not None:
            journal.fail(failure)
        _write_failure_job_manifest(
            manifest_target,
            failure=failure,
            stages=journal.records,
            source=source,
            path_mode=normalized_path_privacy,
            path_salt=path_salt,
            models=selected_models,
            forbidden_paths=[source, media_target, subtitle_target],
        )
        _emit_stage(
            progress_callback,
            active_stage,
            ProgressState.FAILED,
            failure=failure,
        )
        raise
    finally:
        preserve_checkpoint = checkpoint_target.is_file()
        for temporary in (
            media_temporary,
            subtitle_temporary,
            checkpoint_results_temporary,
            manifest_temporary,
        ):
            if preserve_checkpoint and temporary != manifest_temporary:
                continue
            if temporary.exists():
                temporary.unlink()

    return PipelineResult(
        media_output=str(media_target),
        subtitle_output=str(subtitle_target),
        manifest_output=str(manifest_target),
        plan=plan,
        translation_quality=translation_report,
        lint=lint_report,
        verification=verification,
        models=selected_models,
        stages=journal.records,
    )


def _resume_verified_pipeline(
    *,
    checkpoint: JobCheckpoint,
    source: Path,
    source_identity: FileIdentity,
    media_target: Path,
    subtitle_target: Path,
    manifest_target: Path,
    checkpoint_target: Path,
    media_checkpoint: Path,
    subtitle_checkpoint: Path,
    results_checkpoint: Path,
    manifest_temporary: Path,
    plan: PipelinePlan,
    target_language: str,
    path_privacy: ManifestPathMode,
    path_salt: bytes | None,
    hash_artifacts: bool,
    models: tuple[ModelRecord, ...],
    inspect_record: StageRecord,
    target_subtitle_resource: StageResource,
    staged_media_resource: StageResource,
    progress_callback: ProgressCallback | None,
    stage_callback: StageRecordCallback | None,
    resume_manifest_identity: FileIdentity | None,
    overwrite: bool,
) -> PipelineResult:
    restored_records = (
        inspect_record,
        *(_checkpoint_reuse_record(record) for record in checkpoint.stages[1:]),
    )
    journal = StageJournal(stage_callback, records=restored_records)
    active_stage = PipelineStage.PUBLISH
    journal.start(
        StageKind.PUBLISH,
        inputs=[staged_media_resource, target_subtitle_resource],
        device="filesystem",
    )
    _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
    try:
        results = _read_checkpoint_results(results_checkpoint)
        _require_unchanged_source(source, source_identity)
        source_record = artifact_record(
            source,
            role="source-media",
            include_hash=hash_artifacts,
            path_mode=path_privacy,
            path_salt=path_salt,
        )
        output_records = [
            artifact_record(
                media_checkpoint,
                role="media-output",
                include_hash=hash_artifacts,
                recorded_path=media_target,
                path_mode=path_privacy,
                path_salt=path_salt,
            ),
            artifact_record(
                subtitle_checkpoint,
                role="subtitle-output",
                include_hash=hash_artifacts,
                recorded_path=subtitle_target,
                path_mode=path_privacy,
                path_salt=path_salt,
            ),
        ]
        published_resources = [
            StageResource(
                resource_id="published-media",
                role="media-output",
                kind=StageResourceKind.MEDIA,
                media_type="video/x-matroska",
                size_bytes=media_checkpoint.stat().st_size,
            ),
            StageResource(
                resource_id="published-subtitle",
                role="subtitle-output",
                kind=StageResourceKind.SUBTITLE,
                media_type="application/x-subrip",
                size_bytes=subtitle_checkpoint.stat().st_size,
            ),
            StageResource(
                resource_id="published-manifest",
                role="manifest-output",
                kind=StageResourceKind.MANIFEST,
                media_type="application/json",
            ),
        ]
        active_publish = journal.active
        if active_publish is None:
            raise RuntimeError("Publish stage is not active")
        completed_publish = StageRecord(
            stage=active_publish.stage,
            attempt=active_publish.attempt,
            state=StageState.COMPLETED,
            inputs=active_publish.inputs,
            outputs=published_resources,
            evidence=(*active_publish.evidence, journal.measure_active()),
            progress=active_publish.progress,
        )
        manifest = JobManifest(
            created_at=new_manifest_timestamp(),
            operation="embedded-subtitle-pipeline",
            status=JobStatus.COMPLETE,
            path_privacy_mode=path_privacy,
            inputs=[source_record],
            outputs=output_records,
            tools=[tool_record(status) for status in collect_tool_status()],
            models=models,
            stages=(*journal.records[:-1], completed_publish),
            verification=results.verification,
        )
        write_job_manifest(manifest, manifest_temporary)
        _require_unchanged_source(source, source_identity)
        if resume_manifest_identity is not None:
            _remove_resume_failure_manifest(manifest_target, resume_manifest_identity)
        promote_outputs(
            (
                (media_checkpoint, media_target),
                (subtitle_checkpoint, subtitle_target),
                (manifest_temporary, manifest_target),
            ),
            overwrite=overwrite,
        )
        _remove_checkpoint_files(checkpoint_target, results_checkpoint)
        journal.complete(outputs=published_resources)
        _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
    except Exception as error:
        failure = failure_from_exception(error)
        if journal.active is not None:
            journal.fail(failure)
        _write_failure_job_manifest(
            manifest_target,
            failure=failure,
            stages=journal.records,
            source=source,
            path_mode=path_privacy,
            path_salt=path_salt,
            models=models,
            forbidden_paths=[source, media_target, subtitle_target],
        )
        _emit_stage(
            progress_callback,
            active_stage,
            ProgressState.FAILED,
            failure=failure,
        )
        raise
    finally:
        manifest_temporary.unlink(missing_ok=True)

    return PipelineResult(
        media_output=str(media_target),
        subtitle_output=str(subtitle_target),
        manifest_output=str(manifest_target),
        plan=plan,
        translation_quality=results.translation_quality,
        lint=results.lint,
        verification=results.verification,
        models=models,
        resumed=True,
        stages=journal.records,
    )


def _checkpoint_reuse_record(record: StageRecord) -> StageRecord:
    retained_evidence = tuple(item for item in record.evidence if item.code != "stage-runtime")
    runtime = StageEvidence(
        code="stage-runtime",
        source="verified job checkpoint",
        summary="Stage output was reused from a checked local artifact",
        values=[
            StageEvidenceValue(
                name="duration-us",
                value=0,
                unit="microseconds",
            ),
            StageEvidenceValue(name="device", value="checkpoint"),
            StageEvidenceValue(name="cache-hit", value=True),
        ],
    )
    return StageRecord(
        stage=record.stage,
        attempt=record.attempt,
        state=StageState.SKIPPED,
        inputs=record.inputs,
        outputs=record.outputs,
        evidence=(*retained_evidence, runtime),
    )


def _pipeline_configuration_sha256(
    *,
    source_language: str,
    target_language: str,
    source_stream_index: int,
    title: str,
    provider: TranslationProvider,
    model: ModelRecord,
    prompt_version: str,
    response_schema_version: str,
    settings: TranslationSettings,
    hash_media_streams: bool,
    hash_artifacts: bool,
    decode_seconds: float,
    default: bool,
    forced: bool,
    path_privacy: ManifestPathMode,
) -> str:
    provider_name = sanitize_external_text(provider.name, limit=2_000) or "unnamed-provider"
    provider_endpoint = getattr(provider, "base_url", None)
    return job_configuration_sha256(
        {
            "lingomux_version": __version__,
            "source_language": source_language,
            "target_language": target_language,
            "source_stream_index": source_stream_index,
            "subtitle_title": title,
            "subtitle_default": default,
            "subtitle_forced": forced,
            "provider": provider_name,
            "provider_type": f"{type(provider).__module__}.{type(provider).__qualname__}",
            "provider_endpoint": provider_endpoint if isinstance(provider_endpoint, str) else None,
            "model": model.model_dump(mode="json"),
            "prompt_version": prompt_version,
            "response_schema_version": response_schema_version,
            "settings": settings.model_dump(mode="json"),
            "hash_media_streams": hash_media_streams,
            "hash_artifacts": hash_artifacts,
            "decode_seconds": decode_seconds,
            "path_privacy": path_privacy.value,
        }
    )


def _load_pipeline_checkpoint(
    path: Path,
    *,
    configuration_sha256: str,
    source: Path,
    models: tuple[ModelRecord, ...],
    media_target: Path,
    subtitle_target: Path,
) -> tuple[JobCheckpoint | None, dict[str, Path]]:
    if not path.exists():
        return None, {}
    checkpoint = read_job_checkpoint(path)
    if checkpoint.operation != "embedded-subtitle-pipeline":
        raise InvalidInputError("Job checkpoint belongs to a different operation")
    if checkpoint.configuration_sha256 != configuration_sha256:
        raise InvalidInputError("Job checkpoint configuration does not match this run")
    if checkpoint.models != models:
        raise InvalidInputError("Job checkpoint model records do not match this run")
    validate_checkpoint_source(checkpoint.source, expected_path=source)
    expected_stages = (
        StageKind.INSPECT,
        StageKind.EXTRACT,
        StageKind.TRANSLATE,
        StageKind.LINT,
        StageKind.PACKAGE,
        StageKind.VERIFY,
    )
    if tuple(record.stage for record in checkpoint.stages) != expected_stages:
        raise InvalidInputError("Job checkpoint does not end at verified media")
    if any(record.attempt != 1 for record in checkpoint.stages):
        raise InvalidInputError("Job checkpoint contains unexpected stage attempts")
    artifacts = {
        artifact.role: validate_checkpoint_artifact(artifact) for artifact in checkpoint.artifacts
    }
    expected_roles = {"packaged-media", "target-subtitle", "stage-results"}
    if set(artifacts) != expected_roles:
        raise InvalidInputError("Job checkpoint does not contain the verified pipeline artifacts")
    _require_checkpoint_artifact_scope(
        artifacts,
        media_target=media_target,
        subtitle_target=subtitle_target,
        checkpoint_target=path,
    )
    return checkpoint, artifacts


def _require_checkpoint_artifact_scope(
    artifacts: dict[str, Path],
    *,
    media_target: Path,
    subtitle_target: Path,
    checkpoint_target: Path,
) -> None:
    expected = {
        "packaged-media": (media_target.parent, ".mkv"),
        "target-subtitle": (subtitle_target.parent, ".srt"),
        "stage-results": (checkpoint_target.parent, ".json"),
    }
    for role, artifact in artifacts.items():
        parent, suffix = expected[role]
        if (
            artifact.parent != parent
            or artifact.suffix.casefold() != suffix
            or ".lingomux.tmp." not in artifact.name
        ):
            raise InvalidInputError(f"Job checkpoint artifact path is unsafe for role {role}")


def _write_checkpoint_results(results: _CheckpointResults, path: Path) -> None:
    payload = (results.model_dump_json(indent=2) + "\n").encode("utf-8")
    if len(payload) > 5_000_000:
        raise InvalidInputError("Pipeline checkpoint results exceed the 5000000 byte limit")
    try:
        with path.open("xb") as output:
            output.write(payload)
    except OSError as error:
        raise InvalidInputError(f"Cannot write pipeline checkpoint results: {path}") from error


def _read_checkpoint_results(path: Path) -> _CheckpointResults:
    try:
        with path.open("rb") as source:
            payload = source.read(5_000_001)
    except OSError as error:
        raise InvalidInputError(f"Cannot read pipeline checkpoint results: {path}") from error
    if len(payload) > 5_000_000:
        raise InvalidInputError("Pipeline checkpoint results exceed the 5000000 byte limit")
    try:
        return _CheckpointResults.model_validate_json(payload)
    except ValidationError as error:
        raise InvalidInputError(
            "Pipeline checkpoint results do not match schema version 1"
        ) from error


def _validate_resume_failure_manifest(path: Path, checkpoint: JobCheckpoint) -> None:
    try:
        with path.resolve().open("rb") as source:
            payload = source.read(5_000_001)
    except OSError as error:
        raise InvalidInputError(f"Cannot read prior failure manifest: {path}") from error
    if len(payload) > 5_000_000:
        raise InvalidInputError("Prior failure manifest exceeds the 5000000 byte limit")
    try:
        manifest = JobManifest.model_validate_json(payload)
    except ValidationError as error:
        raise InvalidInputError("Existing manifest is not the checkpoint failure record") from error
    if (
        manifest.operation != checkpoint.operation
        or manifest.status is not JobStatus.FAILED
        or manifest.models != checkpoint.models
        or tuple(manifest.stages[: len(checkpoint.stages)]) != checkpoint.stages
    ):
        raise InvalidInputError("Existing manifest is not the checkpoint failure record")


def _remove_resume_failure_manifest(path: Path, expected: FileIdentity) -> None:
    target = path.resolve()
    if file_identity(target) != expected:
        raise InvalidInputError("Prior failure manifest changed before publication")
    try:
        target.unlink()
    except OSError as error:
        raise InvalidInputError("Cannot replace the prior failure manifest") from error


def _remove_checkpoint_files(*paths: Path) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _require_unique_pipeline_paths(*paths: Path) -> None:
    resolved = [path.resolve() for path in paths]
    if len(resolved) != len(set(resolved)):
        raise InvalidInputError("Pipeline outputs, checkpoint, and artifacts must use unique paths")


def _require_unchanged_source(source: Path, expected: FileIdentity) -> None:
    try:
        current = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Source media changed while the pipeline was running") from error
    if current != expected:
        raise InvalidInputError("Source media changed while the pipeline was running")


def _manifest_path_salt(mode: ManifestPathMode, supplied: bytes | None) -> bytes | None:
    if mode is ManifestPathMode.SALTED:
        if supplied == b"":
            raise InvalidInputError("Manifest path salt cannot be empty")
        return supplied if supplied is not None else secrets.token_bytes(32)
    if supplied is not None:
        raise InvalidInputError("Manifest path salt requires salted path privacy")
    return None


def _write_failure_job_manifest(
    output: Path,
    *,
    failure: StageFailure,
    stages: Sequence[StageRecord],
    source: Path,
    path_mode: ManifestPathMode,
    path_salt: bytes | None,
    models: Sequence[ModelRecord] = (),
    forbidden_paths: Sequence[Path] = (),
) -> None:
    try:
        target = output.resolve()
        if target in {path.resolve() for path in forbidden_paths}:
            return
        failure_target = (
            target
            if not target.exists()
            else target.with_name(f"{target.stem}.failed{target.suffix}")
        )
        effective_salt = path_salt
        if path_mode is ManifestPathMode.SALTED and effective_salt is None:
            effective_salt = secrets.token_bytes(32)
        inputs: list[ArtifactRecord] = []
        resolved_source = source.resolve()
        if resolved_source.is_file():
            inputs.append(
                artifact_record(
                    resolved_source,
                    role="source-media",
                    include_hash=False,
                    path_mode=path_mode,
                    path_salt=effective_salt,
                )
            )
        manifest = JobManifest(
            created_at=new_manifest_timestamp(),
            operation="embedded-subtitle-pipeline",
            status=JobStatus.FAILED,
            path_privacy_mode=path_mode,
            inputs=inputs,
            tools=[tool_record(status) for status in collect_tool_status()],
            models=models,
            stages=stages,
            failure=failure,
        )
        write_job_manifest(manifest, failure_target)
    except Exception:
        return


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
        PipelineStage.EXTRACT: "Extract source subtitle",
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
