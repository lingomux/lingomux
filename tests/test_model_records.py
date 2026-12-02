import hashlib
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from lingomux.errors import InvalidInputError
from lingomux.model_records import (
    MAXIMUM_MODEL_INVENTORY_BYTES,
    ModelInventory,
    ModelRecord,
    build_model_record,
    model_artifact_sha256,
    read_model_inventory,
    read_model_inventory_schema,
    require_model_records,
    require_selected_model,
    write_model_inventory,
)

MODEL_SHA256 = "a" * 64


def model_record(*, role: str = "speech-recognition") -> ModelRecord:
    return ModelRecord(
        role=role,
        name="fixture/model",
        revision="0123456789abcdef",
        sha256=MODEL_SHA256,
        license="Apache-2.0",
    )


def test_model_record_requires_traceable_metadata() -> None:
    record = model_record()

    assert record.revision == "0123456789abcdef"
    assert record.sha256 == MODEL_SHA256
    assert record.license == "Apache-2.0"


@pytest.mark.parametrize("field", ["revision", "sha256", "license"])
def test_model_record_rejects_missing_metadata(field: str) -> None:
    payload = model_record().model_dump()
    payload.pop(field)

    with pytest.raises(ValidationError, match=field):
        ModelRecord.model_validate(payload)


@pytest.mark.parametrize("revision", ["latest", "main", "master", "stable", "HEAD"])
def test_model_record_rejects_mutable_revisions(revision: str) -> None:
    payload = model_record().model_dump()
    payload["revision"] = revision

    with pytest.raises(ValidationError, match="immutable version"):
        ModelRecord.model_validate(payload)


@pytest.mark.parametrize("field", ["name", "revision", "license"])
def test_model_record_rejects_placeholder_metadata(field: str) -> None:
    payload = model_record().model_dump()
    payload[field] = "unknown"

    with pytest.raises(ValidationError, match="missing-value marker"):
        ModelRecord.model_validate(payload)


def test_model_record_rejects_non_sha256_checksum() -> None:
    payload = model_record().model_dump()
    payload["sha256"] = "abc123"

    with pytest.raises(ValidationError, match="sha256"):
        ModelRecord.model_validate(payload)


def test_model_record_is_immutable() -> None:
    record = model_record()

    with pytest.raises(ValidationError, match="frozen"):
        record.revision = "changed"  # pyright: ignore[reportAttributeAccessIssue]


def test_automated_run_requires_every_model_role() -> None:
    with pytest.raises(InvalidInputError, match="alignment, translation"):
        require_model_records(
            [model_record()],
            required_roles=("speech-recognition", "translation", "alignment"),
        )


def test_automated_run_rejects_duplicate_model_roles() -> None:
    with pytest.raises(InvalidInputError, match="roles must be unique"):
        require_model_records(
            [model_record(), model_record()],
            required_roles=("speech-recognition",),
        )


def test_automated_run_returns_an_immutable_snapshot() -> None:
    records = [model_record()]

    snapshot = require_model_records(records, required_roles=("speech-recognition",))
    records.clear()

    assert snapshot == (model_record(),)


def test_selected_model_must_match_its_record() -> None:
    record = model_record()

    assert (
        require_selected_model(
            [record],
            role="speech-recognition",
            name="fixture/model",
        )
        == record
    )

    with pytest.raises(InvalidInputError, match="not selected model"):
        require_selected_model(
            [record],
            role="speech-recognition",
            name="different/model",
        )


def test_model_inventory_round_trip_uses_versioned_schema(tmp_path: Path) -> None:
    inventory = ModelInventory(models=[model_record()])

    output = write_model_inventory(inventory, tmp_path / "models.json")
    loaded = read_model_inventory(output)

    assert loaded == inventory
    assert loaded.models == (model_record(),)
    jsonschema.validate(
        loaded.model_dump(mode="json"),
        read_model_inventory_schema(),
        cls=jsonschema.Draft202012Validator,
    )


def test_model_inventory_rejects_duplicate_roles() -> None:
    with pytest.raises(ValidationError, match="roles must be unique"):
        ModelInventory(models=[model_record(), model_record()])


def test_model_inventory_rejects_another_schema_version(tmp_path: Path) -> None:
    source = tmp_path / "models.json"
    source.write_text(
        ModelInventory(models=[model_record()])
        .model_dump_json()
        .replace('"schema_version":"1"', '"schema_version":"2"'),
        encoding="utf-8",
    )

    with pytest.raises(InvalidInputError, match="schema version 1"):
        read_model_inventory(source)


def test_model_inventory_rejects_oversized_input(tmp_path: Path) -> None:
    source = tmp_path / "models.json"
    source.write_bytes(b"x" * (MAXIMUM_MODEL_INVENTORY_BYTES + 1))

    with pytest.raises(InvalidInputError, match="cannot exceed"):
        read_model_inventory(source)


def test_model_inventory_preserves_existing_output(tmp_path: Path) -> None:
    output = tmp_path / "models.json"
    output.write_text("existing", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="already exists"):
        write_model_inventory(ModelInventory(models=[model_record()]), output)

    assert output.read_text(encoding="utf-8") == "existing"


def test_model_artifact_hashes_a_file_with_sha256(tmp_path: Path) -> None:
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model content")

    checksum = model_artifact_sha256(artifact)

    assert checksum == hashlib.sha256(b"model content").hexdigest()


def test_model_bundle_hash_is_independent_of_creation_order(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    (first / "nested").mkdir(parents=True)
    (second / "nested").mkdir(parents=True)
    (first / "config.json").write_text("{}", encoding="utf-8")
    (first / "nested" / "model.bin").write_bytes(b"weights")
    (second / "nested" / "model.bin").write_bytes(b"weights")
    (second / "config.json").write_text("{}", encoding="utf-8")

    first_hash = model_artifact_sha256(first)
    second_hash = model_artifact_sha256(second)
    (second / "nested" / "model.bin").write_bytes(b"changed")

    assert first_hash == second_hash
    assert model_artifact_sha256(second) != first_hash


def test_model_bundle_rejects_an_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="cannot be empty"):
        model_artifact_sha256(tmp_path)


def test_build_model_record_hashes_the_selected_artifact(tmp_path: Path) -> None:
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"model content")

    record = build_model_record(
        artifact,
        role="speech-recognition",
        name="small",
        revision="revision-1",
        license="MIT",
    )

    assert record.sha256 == hashlib.sha256(b"model content").hexdigest()
