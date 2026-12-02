from __future__ import annotations

import math
import platform
import secrets
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux import __version__
from lingomux.doctor import collect_tool_status
from lingomux.errors import InvalidInputError, sanitize_external_text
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
    stages: tuple[StageRecord, ...] = ()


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
    journal.start(StageKind.INSPECT, inputs=[source_resource])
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
        manifest_target = prepare_output(
            manifest_output,
            inputs=(source,),
            overwrite=overwrite,
            suffix=".json",
        )
        media_temporary = temporary_sibling(media_target)
        subtitle_temporary = temporary_sibling(subtitle_target)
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

    active_stage = PipelineStage.EXTRACT
    journal.start(StageKind.EXTRACT, inputs=[source_resource])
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
            journal.start(StageKind.TRANSLATE, inputs=[source_subtitle_resource])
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
            active_stage = PipelineStage.PUBLISH
            journal.start(
                StageKind.PUBLISH,
                inputs=[staged_media_resource, target_subtitle_resource],
            )
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            write_srt(translated, subtitle_temporary)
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
                evidence=active_publish.evidence,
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
        for temporary in (media_temporary, subtitle_temporary, manifest_temporary):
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
