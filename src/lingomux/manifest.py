from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, TypeVar, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

from lingomux.doctor import ToolStatus
from lingomux.errors import InvalidInputError
from lingomux.media.verify import VerificationReport
from lingomux.model_records import ModelRecord
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.stages import StageFailure, StageFailureKind, StageRecord, StageState


class ManifestPathMode(StrEnum):
    ABSOLUTE = "absolute"
    RELATIVE = "relative"
    SALTED = "salted"


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str
    path: str
    size_bytes: int
    sha256: str | None = None


class ToolRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    required: bool
    available: bool
    version: str | None = None


SequenceItem = TypeVar("SequenceItem")


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


ImmutableArtifacts = Annotated[Sequence[ArtifactRecord], AfterValidator(_freeze_sequence)]
ImmutableTools = Annotated[Sequence[ToolRecord], AfterValidator(_freeze_sequence)]
ImmutableSteps = Annotated[Sequence[str], AfterValidator(_freeze_sequence)]
ImmutableStageRecords = Annotated[Sequence[StageRecord], AfterValidator(_freeze_sequence)]
ImmutableModelRecords = Annotated[Sequence[ModelRecord], AfterValidator(_freeze_sequence)]


class PipelineManifest(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        json_schema_extra={
            "$id": "https://lingomux.github.io/schemas/manifest-v3.schema.json",
            "$schema": "https://json-schema.org/draft/2020-12/schema",
        },
    )

    schema_version: Literal["3"] = "3"
    created_at: str
    operation: str
    status: str
    source_kind: str
    source_stream_index: int
    source_language: str
    target_language: str
    subtitle_title: str
    subtitle_default: bool
    subtitle_forced: bool
    provider: str
    model: str
    prompt_version: str = "unspecified"
    response_schema_version: str = "unspecified"
    dialogue_register: str
    max_batch_cues: int
    max_batch_characters: int = 12_000
    max_batch_bytes: int = 48_000
    context_cues: int
    scene_gap_us: int
    hash_media_streams: bool
    hash_artifacts: bool
    path_privacy_mode: ManifestPathMode = ManifestPathMode.ABSOLUTE
    decode_seconds: float
    lingomux_version: str
    python_version: str
    operating_system: str
    glossary_sha256: str | None = None
    lint_error_count: int
    lint_warning_count: int
    translation_error_count: int
    translation_warning_count: int
    inputs: ImmutableArtifacts
    outputs: ImmutableArtifacts
    tools: ImmutableTools
    verification: VerificationReport
    steps: ImmutableSteps

    @field_serializer("inputs", "outputs", "tools", "steps")
    def serialize_sequences(self, value: Sequence[object]) -> list[object]:
        return list(value)


class JobStatus(StrEnum):
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobManifest(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        json_schema_extra={
            "$id": "https://lingomux.github.io/schemas/manifest-v4.schema.json",
            "$schema": "https://json-schema.org/draft/2020-12/schema",
        },
    )

    schema_version: Literal["4"] = "4"
    created_at: str
    operation: str
    status: JobStatus
    path_privacy_mode: ManifestPathMode = ManifestPathMode.ABSOLUTE
    inputs: ImmutableArtifacts = Field(default_factory=tuple, validate_default=True)
    outputs: ImmutableArtifacts = Field(default_factory=tuple, validate_default=True)
    tools: ImmutableTools = Field(default_factory=tuple, validate_default=True)
    models: ImmutableModelRecords = Field(default_factory=tuple, validate_default=True)
    stages: ImmutableStageRecords = Field(default_factory=tuple, validate_default=True)
    failure: StageFailure | None = None
    verification: VerificationReport | None = None

    @model_validator(mode="after")
    def validate_terminal_state(self) -> JobManifest:
        if not self.stages:
            raise ValueError("job manifest requires at least one stage record")
        model_roles = [model.role for model in self.models]
        if len(model_roles) != len(set(model_roles)):
            raise ValueError("job manifest model roles must be unique")
        stage_attempts = [(stage.stage, stage.attempt) for stage in self.stages]
        if len(stage_attempts) != len(set(stage_attempts)):
            raise ValueError("job manifest stage attempts must be unique")
        if any(
            resource.location is not None
            for stage in self.stages
            for resource in (*stage.inputs, *stage.outputs)
        ):
            raise ValueError("job manifest stage resources cannot contain locations")
        if any(stage.state in {StageState.PENDING, StageState.RUNNING} for stage in self.stages):
            raise ValueError("terminal job manifest cannot contain active stage records")
        if self.status is JobStatus.COMPLETE:
            if self.failure is not None:
                raise ValueError("completed job manifest cannot contain a failure")
            if any(
                stage.state in {StageState.FAILED, StageState.CANCELLED} for stage in self.stages
            ):
                raise ValueError("completed job manifest cannot contain failed stages")
        else:
            if self.failure is None:
                raise ValueError("failed or cancelled job manifest requires a failure")
            if self.failure.recovery is None:
                raise ValueError("terminal job failure requires recovery instructions")
            expected_state = (
                StageState.CANCELLED if self.status is JobStatus.CANCELLED else StageState.FAILED
            )
            if self.stages[-1].state is not expected_state:
                raise ValueError("last stage state must match the terminal job status")
            if self.stages[-1].failure != self.failure:
                raise ValueError("last stage failure must match the job failure")
            if self.status is JobStatus.CANCELLED:
                if self.failure.kind is not StageFailureKind.CANCELLED:
                    raise ValueError("cancelled job requires a cancellation failure")
            elif self.failure.kind is StageFailureKind.CANCELLED:
                raise ValueError("failed job cannot contain a cancellation failure")
        return self

    @field_serializer("inputs", "outputs", "tools", "models", "stages")
    def serialize_job_sequences(self, value: Sequence[object]) -> list[object]:
        return list(value)


def read_manifest_schema() -> dict[str, object]:
    resource = files("lingomux.schemas").joinpath("manifest-v3.schema.json")
    value = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("Packaged manifest schema must be a JSON object")
    return cast(dict[str, object], value)


def read_job_manifest_schema() -> dict[str, object]:
    resource = files("lingomux.schemas").joinpath("manifest-v4.schema.json")
    value = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("Packaged job manifest schema must be a JSON object")
    return cast(dict[str, object], value)


def new_manifest_timestamp() -> str:
    return datetime.now(UTC).isoformat()


def tool_record(status: ToolStatus) -> ToolRecord:
    return ToolRecord(
        name=status.name,
        required=status.required,
        available=status.available,
        version=status.version,
    )


def artifact_record(
    path: Path,
    *,
    role: str,
    include_hash: bool,
    recorded_path: Path | None = None,
    path_mode: ManifestPathMode = ManifestPathMode.ABSOLUTE,
    path_salt: bytes | None = None,
) -> ArtifactRecord:
    resolved = path.resolve()
    stat = resolved.stat()
    identity_path = (recorded_path or resolved).resolve()
    return ArtifactRecord(
        role=role,
        path=_recorded_path(identity_path, mode=path_mode, salt=path_salt),
        size_bytes=stat.st_size,
        sha256=file_sha256(resolved) if include_hash else None,
    )


def _recorded_path(path: Path, *, mode: ManifestPathMode, salt: bytes | None) -> str:
    try:
        normalized_mode = ManifestPathMode(mode)
    except ValueError as error:
        raise InvalidInputError(f"Unknown manifest path privacy mode: {mode}") from error
    if normalized_mode is not ManifestPathMode.SALTED and salt is not None:
        raise InvalidInputError("Manifest path salt requires salted privacy mode")
    if normalized_mode is ManifestPathMode.ABSOLUTE:
        return str(path)
    if normalized_mode is ManifestPathMode.RELATIVE:
        return path.name
    effective_salt = salt if salt is not None else secrets.token_bytes(32)
    if not effective_salt:
        raise InvalidInputError("Manifest path salt cannot be empty")
    digest = hashlib.sha256(effective_salt + b"\0" + os.fsencode(path)).hexdigest()
    return f"sha256:{digest}"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def glossary_sha256(glossary: Mapping[str, str]) -> str | None:
    if not glossary:
        return None
    content = json.dumps(
        dict(glossary),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def write_manifest(
    manifest: PipelineManifest,
    path: Path,
    *,
    overwrite: bool = False,
) -> Path:
    return _write_manifest_document(manifest, path, overwrite=overwrite)


def write_job_manifest(
    manifest: JobManifest,
    path: Path,
    *,
    overwrite: bool = False,
) -> Path:
    return _write_manifest_document(manifest, path, overwrite=overwrite)


def _write_manifest_document(
    manifest: BaseModel,
    path: Path,
    *,
    overwrite: bool,
) -> Path:
    target = prepare_output(path, overwrite=overwrite, suffix=".json")
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(
            manifest.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except InvalidInputError:
        if temporary.exists():
            temporary.unlink()
        raise
    except OSError as error:
        if temporary.exists():
            temporary.unlink()
        raise InvalidInputError(f"Cannot write job manifest: {target}") from error
    return target
