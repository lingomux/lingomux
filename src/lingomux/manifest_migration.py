from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import cast

import jsonschema
from pydantic import ValidationError

from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.manifest import (
    JobManifest,
    JobStatus,
    ManifestPathMode,
    PipelineManifest,
    read_manifest_schema,
    write_job_manifest,
)
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageKind,
    StageRecord,
    StageState,
)

MAXIMUM_MIGRATION_INPUT_BYTES = 5_000_000
LEGACY_STAGE_ALIASES = {
    "mux": StageKind.PACKAGE,
    "validate": StageKind.LINT,
}


def migrate_manifest_v3(manifest: PipelineManifest) -> JobManifest:
    """Convert a completed version 3 pipeline manifest to version 4."""

    _validate_legacy_completion(manifest)
    try:
        return JobManifest(
            created_at=manifest.created_at,
            operation=manifest.operation,
            status=JobStatus.COMPLETE,
            path_privacy_mode=manifest.path_privacy_mode,
            inputs=tuple(manifest.inputs),
            outputs=tuple(manifest.outputs),
            tools=manifest.tools,
            stages=_migrate_stages(manifest),
            verification=manifest.verification,
        )
    except ValidationError as error:
        raise InvalidInputError(
            "Source manifest cannot be represented by schema version 4"
        ) from error


def migrate_manifest_file(
    source: Path,
    output: Path,
    *,
    overwrite: bool = False,
) -> JobManifest:
    source_path = source.resolve()
    output_path = output.resolve()
    if source_path == output_path:
        raise InvalidInputError("Manifest migration output cannot replace the source manifest")
    manifest = read_manifest_v3(source_path)
    if (
        manifest.path_privacy_mode is ManifestPathMode.RELATIVE
        and source_path.parent != output_path.parent
    ):
        raise InvalidInputError(
            "Relative-path manifest migration output must stay next to the source manifest"
        )
    migrated = migrate_manifest_v3(manifest)
    write_job_manifest(migrated, output_path, overwrite=overwrite)
    return migrated


def read_manifest_v3(path: Path) -> PipelineManifest:
    source = path.resolve()
    try:
        with source.open("rb") as manifest_file:
            payload = manifest_file.read(MAXIMUM_MIGRATION_INPUT_BYTES + 1)
    except OSError as error:
        raise InvalidInputError(f"Cannot read source manifest: {source}") from error
    if len(payload) > MAXIMUM_MIGRATION_INPUT_BYTES:
        raise InvalidInputError(
            f"Source manifest cannot exceed {MAXIMUM_MIGRATION_INPUT_BYTES} bytes"
        )
    try:
        raw_document: object = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidInputError("Source manifest is not valid UTF-8 JSON") from error
    if not isinstance(raw_document, dict):
        raise InvalidInputError("Source manifest root must be a JSON object")
    document = cast(dict[str, object], raw_document)
    if document.get("schema_version") != "3":
        raise InvalidInputError("Source manifest must use schema version 3")
    try:
        jsonschema.validate(
            document,
            read_manifest_schema(),
            cls=jsonschema.Draft202012Validator,
        )
        return PipelineManifest.model_validate(document)
    except (jsonschema.SchemaError, jsonschema.ValidationError, ValidationError) as error:
        raise InvalidInputError("Source manifest does not match schema version 3") from error


def _validate_legacy_completion(manifest: PipelineManifest) -> None:
    if manifest.status != "complete":
        raise InvalidInputError("Only completed version 3 manifests can be migrated")
    if not manifest.verification.passed:
        raise InvalidInputError("Completed source manifest contains failed media verification")
    counts = (
        manifest.lint_error_count,
        manifest.lint_warning_count,
        manifest.translation_error_count,
        manifest.translation_warning_count,
    )
    if any(value < 0 for value in counts):
        raise InvalidInputError("Source manifest contains a negative quality count")
    tool_names = [tool.name for tool in manifest.tools]
    if len(tool_names) != len(set(tool_names)):
        raise InvalidInputError("Source manifest contains duplicate tool records")
    if any(tool.required and not tool.available for tool in manifest.tools):
        raise InvalidInputError("Completed source manifest lists unavailable required tools")
    artifact_roles = [artifact.role for artifact in (*manifest.inputs, *manifest.outputs)]
    if len(artifact_roles) != len(set(artifact_roles)):
        raise InvalidInputError("Source manifest contains duplicate artifact roles")
    if len(manifest.steps) != len(set(manifest.steps)):
        raise InvalidInputError("Source manifest contains duplicate stage names")
    if not math.isfinite(manifest.decode_seconds):
        raise InvalidInputError("Source manifest contains a non-finite decode duration")


def _migrate_stages(manifest: PipelineManifest) -> tuple[StageRecord, ...]:
    attempts: Counter[StageKind] = Counter()
    stages: list[StageRecord] = []
    for original_step in manifest.steps:
        stage = _legacy_stage_kind(original_step)
        attempts[stage] += 1
        if attempts[stage] > 100:
            raise InvalidInputError(f"Source manifest has too many stages mapped to {stage.value}")
        stages.append(
            StageRecord(
                stage=stage,
                attempt=attempts[stage],
                state=StageState.COMPLETED,
                evidence=[
                    StageEvidence(
                        code="legacy-stage",
                        source="manifest version 3 migration",
                        summary="Stage completion was retained from the source manifest",
                        values=[
                            StageEvidenceValue(
                                name="original-step",
                                value=_legacy_text(original_step),
                            )
                        ],
                    ),
                    _legacy_runtime_evidence(),
                ],
            )
        )

    attempts[StageKind.PUBLISH] += 1
    stages.append(
        StageRecord(
            stage=StageKind.PUBLISH,
            attempt=attempts[StageKind.PUBLISH],
            state=StageState.COMPLETED,
            evidence=[
                StageEvidence(
                    code="manifest-migration",
                    source="manifest version 3 migration",
                    summary="Version 3 fields were retained as version 4 evidence",
                    values=_migration_values(manifest),
                ),
                _legacy_runtime_evidence(),
            ],
        )
    )
    return tuple(stages)


def _legacy_stage_kind(value: str) -> StageKind:
    normalized = value.strip().casefold()
    if normalized in LEGACY_STAGE_ALIASES:
        return LEGACY_STAGE_ALIASES[normalized]
    try:
        return StageKind(normalized)
    except ValueError:
        return StageKind.INSPECT


def _migration_values(manifest: PipelineManifest) -> tuple[StageEvidenceValue, ...]:
    values = [
        StageEvidenceValue(name="source-schema-version", value="3"),
        StageEvidenceValue(name="source-status", value=_legacy_text(manifest.status)),
        StageEvidenceValue(name="source-kind", value=_legacy_text(manifest.source_kind)),
        StageEvidenceValue(name="source-stream-index", value=manifest.source_stream_index),
        StageEvidenceValue(name="source-language", value=_legacy_text(manifest.source_language)),
        StageEvidenceValue(name="target-language", value=_legacy_text(manifest.target_language)),
        StageEvidenceValue(name="subtitle-title", value=_legacy_text(manifest.subtitle_title)),
        StageEvidenceValue(name="subtitle-default", value=manifest.subtitle_default),
        StageEvidenceValue(name="subtitle-forced", value=manifest.subtitle_forced),
        StageEvidenceValue(name="provider", value=_legacy_text(manifest.provider)),
        StageEvidenceValue(name="model-name", value=_legacy_text(manifest.model)),
        StageEvidenceValue(name="prompt-version", value=_legacy_text(manifest.prompt_version)),
        StageEvidenceValue(
            name="response-schema-version",
            value=_legacy_text(manifest.response_schema_version),
        ),
        StageEvidenceValue(
            name="dialogue-register",
            value=_legacy_text(manifest.dialogue_register),
        ),
        StageEvidenceValue(name="max-batch-cues", value=manifest.max_batch_cues),
        StageEvidenceValue(
            name="max-batch-characters",
            value=manifest.max_batch_characters,
        ),
        StageEvidenceValue(name="max-batch-bytes", value=manifest.max_batch_bytes),
        StageEvidenceValue(name="context-cues", value=manifest.context_cues),
        StageEvidenceValue(name="scene-gap-us", value=manifest.scene_gap_us),
        StageEvidenceValue(name="hash-media-streams", value=manifest.hash_media_streams),
        StageEvidenceValue(name="hash-artifacts", value=manifest.hash_artifacts),
        StageEvidenceValue(name="decode-seconds", value=manifest.decode_seconds),
        StageEvidenceValue(
            name="lingomux-version",
            value=_legacy_text(manifest.lingomux_version),
        ),
        StageEvidenceValue(name="python-version", value=_legacy_text(manifest.python_version)),
        StageEvidenceValue(
            name="operating-system",
            value=_legacy_text(manifest.operating_system),
        ),
        StageEvidenceValue(name="lint-error-count", value=manifest.lint_error_count),
        StageEvidenceValue(name="lint-warning-count", value=manifest.lint_warning_count),
        StageEvidenceValue(
            name="translation-error-count",
            value=manifest.translation_error_count,
        ),
        StageEvidenceValue(
            name="translation-warning-count",
            value=manifest.translation_warning_count,
        ),
    ]
    if manifest.glossary_sha256 is not None:
        values.append(
            StageEvidenceValue(
                name="glossary-sha256",
                value=_legacy_text(manifest.glossary_sha256),
            )
        )
    for direction, artifacts in (("input", manifest.inputs), ("output", manifest.outputs)):
        values.extend(
            StageEvidenceValue(
                name=f"{direction}-{index}-role",
                value=_legacy_text(artifact.role),
            )
            for index, artifact in enumerate(artifacts, start=1)
        )
    return tuple(values)


def _legacy_runtime_evidence() -> StageEvidence:
    return StageEvidence(
        code="stage-runtime",
        source="manifest version 3 migration",
        summary="The source manifest did not record stage runtime measurements",
        values=[
            StageEvidenceValue(name="duration-us", value=0, unit="microseconds"),
            StageEvidenceValue(name="duration-known", value=False),
            StageEvidenceValue(name="device", value="legacy-manifest"),
            StageEvidenceValue(name="cache-hit", value=False),
        ],
    )


def _legacy_text(value: str) -> str:
    return sanitize_external_text(value, limit=2_000) or "empty"
