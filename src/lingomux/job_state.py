from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_serializer,
    field_validator,
    model_validator,
)

from lingomux.errors import InvalidInputError
from lingomux.manifest import file_sha256
from lingomux.model_records import ModelRecord
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)
from lingomux.stages import StageRecord, StageState

MAXIMUM_JOB_CHECKPOINT_BYTES = 5_000_000
SequenceItem = TypeVar("SequenceItem")


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


ImmutableCheckpointArtifacts = Annotated[
    Sequence["CheckpointArtifact"],
    Field(max_length=20),
    AfterValidator(_freeze_sequence),
]
ImmutableCheckpointStages = Annotated[
    Sequence[StageRecord],
    Field(max_length=20),
    AfterValidator(_freeze_sequence),
]
ImmutableCheckpointModels = Annotated[
    Sequence[ModelRecord],
    Field(max_length=10),
    AfterValidator(_freeze_sequence),
]


class CheckpointSource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(min_length=1, max_length=32_768)
    device: int
    inode: int
    size: int = Field(ge=0)
    modified_ns: int = Field(ge=0)
    changed_ns: int = Field(ge=0)

    @field_validator("path")
    @classmethod
    def require_absolute_path(cls, value: str) -> str:
        normalized = value.strip()
        if normalized != value or not Path(value).is_absolute():
            raise ValueError("checkpoint source path must be absolute and trimmed")
        return value


class CheckpointArtifact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str = Field(pattern=r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", max_length=100)
    path: str = Field(min_length=1, max_length=32_768)
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("path")
    @classmethod
    def require_absolute_path(cls, value: str) -> str:
        normalized = value.strip()
        if normalized != value or not Path(value).is_absolute():
            raise ValueError("checkpoint artifact path must be absolute and trimmed")
        return value


class JobCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"] = "1"
    operation: str = Field(pattern=r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", max_length=100)
    configuration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: CheckpointSource
    artifacts: ImmutableCheckpointArtifacts = Field(min_length=1)
    models: ImmutableCheckpointModels = Field(default_factory=tuple, validate_default=True)
    stages: ImmutableCheckpointStages = Field(min_length=1)

    @model_validator(mode="after")
    def validate_checkpoint(self) -> JobCheckpoint:
        roles = [artifact.role for artifact in self.artifacts]
        if len(roles) != len(set(roles)):
            raise ValueError("checkpoint artifact roles must be unique")
        model_roles = [model.role for model in self.models]
        if len(model_roles) != len(set(model_roles)):
            raise ValueError("checkpoint model roles must be unique")
        attempts = [(stage.stage, stage.attempt) for stage in self.stages]
        if len(attempts) != len(set(attempts)):
            raise ValueError("checkpoint stage attempts must be unique")
        if any(
            stage.state not in {StageState.COMPLETED, StageState.SKIPPED} for stage in self.stages
        ):
            raise ValueError("checkpoint stages must be completed or skipped")
        return self

    @field_serializer("artifacts", "models", "stages")
    def serialize_sequences(self, value: Sequence[object]) -> list[object]:
        return list(value)


def job_configuration_sha256(configuration: Mapping[str, object]) -> str:
    try:
        payload = json.dumps(
            configuration,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise InvalidInputError("Job checkpoint configuration must be finite JSON data") from error
    return hashlib.sha256(payload).hexdigest()


def checkpoint_source(path: Path) -> CheckpointSource:
    source = path.resolve()
    identity = file_identity(source)
    return CheckpointSource(path=str(source), **_identity_payload(identity))


def validate_checkpoint_source(record: CheckpointSource, *, expected_path: Path) -> Path:
    source = Path(record.path).resolve()
    if source != expected_path.resolve():
        raise InvalidInputError("Job checkpoint belongs to a different source file")
    current = file_identity(source)
    if current != FileIdentity(**record.model_dump(exclude={"path"})):
        raise InvalidInputError("Job checkpoint source file changed")
    return source


def checkpoint_artifact(path: Path, *, role: str) -> CheckpointArtifact:
    artifact = path.resolve()
    identity = file_identity(artifact)
    return CheckpointArtifact(
        role=role,
        path=str(artifact),
        size_bytes=identity.size,
        sha256=file_sha256(artifact),
    )


def validate_checkpoint_artifact(record: CheckpointArtifact) -> Path:
    artifact = Path(record.path).resolve()
    identity = file_identity(artifact)
    if identity.size != record.size_bytes:
        raise InvalidInputError(f"Job checkpoint artifact size changed for role {record.role}")
    if file_sha256(artifact) != record.sha256:
        raise InvalidInputError(f"Job checkpoint artifact checksum changed for role {record.role}")
    return artifact


def read_job_checkpoint(path: Path) -> JobCheckpoint:
    source = path.resolve()
    try:
        with source.open("rb") as checkpoint_file:
            payload = checkpoint_file.read(MAXIMUM_JOB_CHECKPOINT_BYTES + 1)
    except OSError as error:
        raise InvalidInputError(f"Cannot read job checkpoint: {source}") from error
    if len(payload) > MAXIMUM_JOB_CHECKPOINT_BYTES:
        raise InvalidInputError(
            f"Job checkpoint cannot exceed {MAXIMUM_JOB_CHECKPOINT_BYTES} bytes"
        )
    try:
        return JobCheckpoint.model_validate_json(payload)
    except ValidationError as error:
        raise InvalidInputError("Job checkpoint does not match schema version 1") from error


def write_job_checkpoint(checkpoint: JobCheckpoint, output: Path) -> Path:
    protected_inputs = (Path(checkpoint.source.path),) + tuple(
        Path(artifact.path) for artifact in checkpoint.artifacts
    )
    target = prepare_output(
        output,
        inputs=protected_inputs,
        overwrite=True,
        suffix=".json",
    )
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(
            checkpoint.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        promote_outputs(((temporary, target),), overwrite=True)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _identity_payload(identity: FileIdentity) -> dict[str, int]:
    return {
        "device": identity.device,
        "inode": identity.inode,
        "size": identity.size,
        "modified_ns": identity.modified_ns,
        "changed_ns": identity.changed_ns,
    }
