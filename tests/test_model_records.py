import pytest
from pydantic import ValidationError

from lingomux.errors import InvalidInputError
from lingomux.model_records import ModelRecord, require_model_records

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
