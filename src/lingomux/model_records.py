from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections.abc import Iterable, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, Protocol, TypeVar, cast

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

from lingomux.errors import BIDI_CONTROLS, InvalidInputError
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling

MODEL_ROLE = re.compile(r"^[a-z][a-z0-9]*(?:[._:-][a-z0-9]+)*$")
SHA256_DIGEST = re.compile(r"^[0-9a-f]{64}$")
UNPINNED_REVISIONS = frozenset({"head", "latest", "main", "master", "stable"})
MISSING_VALUES = frozenset({"n/a", "none", "unknown", "unspecified"})
MAXIMUM_MODEL_INVENTORY_BYTES = 1_000_000
MODEL_BUNDLE_DOMAIN = b"lingomux-model-bundle-v1\0"

SequenceItem = TypeVar("SequenceItem")


class _HashSink(Protocol):
    def update(self, value: bytes, /) -> None: ...


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


def _validated_text(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized or any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"} or character in BIDI_CONTROLS
        for character in normalized
    ):
        raise ValueError(f"{label} must be a trimmed single line")
    return normalized


class ModelRecord(BaseModel):
    """Immutable identity and license metadata for one selected model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str = Field(pattern=MODEL_ROLE.pattern, max_length=100)
    name: str = Field(min_length=1, max_length=500)
    revision: str = Field(min_length=1, max_length=500)
    sha256: str = Field(pattern=SHA256_DIGEST.pattern)
    license: str = Field(min_length=1, max_length=500)

    @field_validator("name", "revision", "license")
    @classmethod
    def validate_text(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "value")
        normalized = _validated_text(value, label=f"model {field_name}")
        if normalized.casefold() in MISSING_VALUES:
            raise ValueError(f"model {field_name} cannot be a missing-value marker")
        return normalized

    @field_validator("revision")
    @classmethod
    def require_pinned_revision(cls, value: str) -> str:
        if value.casefold() in UNPINNED_REVISIONS:
            raise ValueError("model revision must identify an immutable version")
        return value


ImmutableModelRecords = Annotated[Sequence[ModelRecord], AfterValidator(_freeze_sequence)]


class ModelInventory(BaseModel):
    """Versioned model records supplied to an automated job."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        json_schema_extra={
            "$id": "https://lingomux.github.io/schemas/model-inventory-v1.schema.json",
            "$schema": "https://json-schema.org/draft/2020-12/schema",
        },
    )

    schema_version: Literal["1"] = "1"
    models: ImmutableModelRecords = Field(min_length=1)

    @model_validator(mode="after")
    def reject_duplicate_roles(self) -> ModelInventory:
        roles = [model.role for model in self.models]
        if len(roles) != len(set(roles)):
            raise ValueError("model inventory roles must be unique")
        return self

    @field_serializer("models")
    def serialize_models(self, value: Sequence[ModelRecord]) -> list[ModelRecord]:
        return list(value)


def read_model_inventory(path: Path) -> ModelInventory:
    source = path.resolve()
    try:
        with source.open("rb") as inventory_file:
            payload = inventory_file.read(MAXIMUM_MODEL_INVENTORY_BYTES + 1)
    except OSError as error:
        raise InvalidInputError(f"Cannot read model inventory: {source}") from error
    if len(payload) > MAXIMUM_MODEL_INVENTORY_BYTES:
        raise InvalidInputError(
            f"Model inventory cannot exceed {MAXIMUM_MODEL_INVENTORY_BYTES} bytes"
        )
    try:
        return ModelInventory.model_validate_json(payload)
    except ValidationError as error:
        raise InvalidInputError("Model inventory does not match schema version 1") from error


def write_model_inventory(
    inventory: ModelInventory,
    output: Path,
    *,
    overwrite: bool = False,
) -> Path:
    target = prepare_output(output, overwrite=overwrite, suffix=".json")
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(
            inventory.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        promote_outputs(((temporary, target),), overwrite=overwrite)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def read_model_inventory_schema() -> dict[str, object]:
    resource = files("lingomux.schemas").joinpath("model-inventory-v1.schema.json")
    try:
        document = json.loads(resource.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise RuntimeError("Packaged model inventory schema is invalid") from error
    if not isinstance(document, dict):
        raise RuntimeError("Packaged model inventory schema must be a JSON object")
    return cast(dict[str, object], document)


def model_artifact_sha256(path: Path) -> str:
    candidate = path.absolute()
    try:
        if _is_link_like(candidate):
            raise InvalidInputError(f"Model artifact cannot be a link: {candidate}")
        artifact = candidate.resolve(strict=True)
    except OSError as error:
        raise InvalidInputError(f"Model artifact does not exist: {candidate}") from error
    if artifact.is_file():
        return _hash_model_file(artifact)
    if not artifact.is_dir():
        raise InvalidInputError(f"Model artifact does not exist: {artifact}")

    files = _model_bundle_files(artifact)
    if not files:
        raise InvalidInputError("Model artifact directory cannot be empty")
    digest = hashlib.sha256(MODEL_BUNDLE_DOMAIN)
    for model_file in files:
        relative_bytes = model_file.relative_to(artifact).as_posix().encode("utf-8")
        digest.update(len(relative_bytes).to_bytes(4, "big"))
        digest.update(relative_bytes)
        size = model_file.stat().st_size
        digest.update(size.to_bytes(8, "big"))
        _update_file_hash(digest, model_file)
    if _model_bundle_files(artifact) != files:
        raise InvalidInputError("Model artifact directory changed while it was hashed")
    return digest.hexdigest()


def verify_model_directory(path: Path, *, sha256: str, label: str) -> Path:
    if not path.is_dir():
        raise InvalidInputError(f"{label} must be a local model directory: {path}")
    if model_artifact_sha256(path) != sha256:
        raise InvalidInputError(f"{label} does not match its recorded SHA-256: {path}")
    return path.resolve()


def build_model_record(
    artifact: Path,
    *,
    role: str,
    name: str,
    revision: str,
    license: str,
) -> ModelRecord:
    return ModelRecord(
        role=role,
        name=name,
        revision=revision,
        sha256=model_artifact_sha256(artifact),
        license=license,
    )


def _hash_model_file(path: Path) -> str:
    digest = hashlib.sha256()
    _update_file_hash(digest, path)
    return digest.hexdigest()


def _update_file_hash(digest: _HashSink, path: Path) -> None:
    try:
        before = path.stat()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        after = path.stat()
    except OSError as error:
        raise InvalidInputError(f"Cannot hash model artifact file: {path}") from error
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ino,
    ):
        raise InvalidInputError(f"Model artifact file changed while it was hashed: {path}")


def _model_bundle_files(root: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    try:
        for directory, directory_names, file_names in os.walk(root, followlinks=False):
            current = Path(directory)
            for name in directory_names:
                candidate = current / name
                if _is_link_like(candidate):
                    raise InvalidInputError(
                        f"Model artifact directories cannot contain links: {candidate}"
                    )
            for name in file_names:
                candidate = current / name
                if _is_link_like(candidate) or not candidate.is_file():
                    raise InvalidInputError(
                        f"Model artifact directories require regular files: {candidate}"
                    )
                files.append(candidate)
    except OSError as error:
        raise InvalidInputError(f"Cannot inspect model artifact directory: {root}") from error
    return tuple(sorted(files, key=lambda item: item.relative_to(root).as_posix()))


def _is_link_like(path: Path) -> bool:
    metadata = path.lstat()
    attributes = getattr(metadata, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return path.is_symlink() or bool(attributes & reparse_flag)


def require_model_records(
    records: Sequence[ModelRecord],
    *,
    required_roles: Iterable[str],
) -> tuple[ModelRecord, ...]:
    """Validate model records before an automated run starts."""

    frozen = tuple(records)
    roles = [record.role for record in frozen]
    if len(roles) != len(set(roles)):
        raise InvalidInputError("Model record roles must be unique")

    required: set[str] = set()
    for role in required_roles:
        normalized = role.strip()
        if MODEL_ROLE.fullmatch(normalized) is None:
            raise InvalidInputError(f"Invalid required model role: {role}")
        required.add(normalized)

    missing = sorted(required.difference(roles))
    if missing:
        raise InvalidInputError(f"Missing model records for roles: {', '.join(missing)}")
    return frozen


def require_selected_model(
    records: Sequence[ModelRecord],
    *,
    role: str,
    name: str,
) -> ModelRecord:
    validated = require_model_records(records, required_roles=(role,))
    record = next(item for item in validated if item.role == role)
    try:
        selected_name = _validated_text(name, label="selected model name")
    except ValueError as error:
        raise InvalidInputError(str(error)) from error
    if record.name != selected_name:
        raise InvalidInputError(
            f"Model record for {role} names {record.name!r}, not selected model {selected_name!r}"
        )
    return record
