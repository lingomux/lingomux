from __future__ import annotations

import math
import platform
import secrets
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux import __version__
from lingomux.doctor import collect_tool_status
from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag, normalize_translation_target
from lingomux.manifest import (
    ManifestPathMode,
    PipelineManifest,
    artifact_record,
    glossary_sha256,
    new_manifest_timestamp,
    tool_record,
    write_manifest,
)
from lingomux.media import extract_subtitle, mux_subtitle, verify_muxed_media
from lingomux.media.mux import validate_subtitle_title
from lingomux.media.verify import VerificationReport
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)
from lingomux.planning import PipelinePlan, plan_pipeline
from lingomux.progress import PipelineStage, ProgressCallback, ProgressState, emit_progress
from lingomux.stages import StageFailure, failure_from_exception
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
) -> PipelineResult:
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
        _emit_stage(
            progress_callback,
            PipelineStage.INSPECT,
            ProgressState.FAILED,
            failure=failure_from_exception(error),
        )
        raise
    _emit_stage(progress_callback, PipelineStage.INSPECT, ProgressState.COMPLETED)

    active_stage = PipelineStage.EXTRACT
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
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.TRANSLATE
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
            _emit_warning_count(
                progress_callback,
                active_stage,
                translation_report.warning_count,
                label="Translation checks",
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.LINT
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
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.MUX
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
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.VERIFY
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
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
            active_stage = PipelineStage.PUBLISH
            _emit_stage(progress_callback, active_stage, ProgressState.STARTED)
            write_srt(translated, subtitle_temporary)
            source_record = artifact_record(
                source,
                role="media",
                include_hash=hash_artifacts,
                path_mode=normalized_path_privacy,
                path_salt=path_salt,
            )
            _require_unchanged_source(source, source_identity)

            manifest = PipelineManifest(
                created_at=new_manifest_timestamp(),
                operation="embedded-subtitle-pipeline",
                status="complete",
                source_kind=plan.source_kind,
                source_stream_index=plan.source_stream_index,
                source_language=normalized_source_language,
                target_language=normalized_target_language,
                subtitle_title=normalized_title,
                subtitle_default=default,
                subtitle_forced=forced,
                provider=provider.name,
                model=model_name,
                prompt_version=prompt_version,
                response_schema_version=response_schema_version,
                dialogue_register=settings.dialogue_register,
                max_batch_cues=settings.max_batch_cues,
                max_batch_characters=settings.max_batch_characters,
                max_batch_bytes=settings.max_batch_bytes,
                context_cues=settings.context_cues,
                scene_gap_us=settings.scene_gap_us,
                hash_media_streams=hash_media_streams,
                hash_artifacts=hash_artifacts,
                path_privacy_mode=normalized_path_privacy,
                decode_seconds=decode_seconds,
                lingomux_version=__version__,
                python_version=platform.python_version(),
                operating_system=f"{platform.system()} {platform.release()}",
                glossary_sha256=glossary_sha256(settings.glossary),
                lint_error_count=lint_report.error_count,
                lint_warning_count=lint_report.warning_count,
                translation_error_count=translation_report.error_count,
                translation_warning_count=translation_report.warning_count,
                inputs=[source_record],
                outputs=[
                    artifact_record(
                        media_temporary,
                        role="media",
                        include_hash=hash_artifacts,
                        recorded_path=media_target,
                        path_mode=normalized_path_privacy,
                        path_salt=path_salt,
                    ),
                    artifact_record(
                        subtitle_temporary,
                        role="subtitle",
                        include_hash=hash_artifacts,
                        recorded_path=subtitle_target,
                        path_mode=normalized_path_privacy,
                        path_salt=path_salt,
                    ),
                ],
                tools=[tool_record(status) for status in collect_tool_status()],
                verification=verification,
                steps=["inspect", "extract", "translate", "lint", "mux", "verify"],
            )
            write_manifest(manifest, manifest_temporary)
            _require_unchanged_source(source, source_identity)
            promote_outputs(
                (
                    (media_temporary, media_target),
                    (subtitle_temporary, subtitle_target),
                    (manifest_temporary, manifest_target),
                ),
                overwrite=overwrite,
            )
            _emit_stage(progress_callback, active_stage, ProgressState.COMPLETED)
    except Exception as error:
        _emit_stage(
            progress_callback,
            active_stage,
            ProgressState.FAILED,
            failure=failure_from_exception(error),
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
