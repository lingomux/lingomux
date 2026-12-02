import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from lingomux.errors import InvalidInputError
from lingomux.job_state import (
    MAXIMUM_JOB_CHECKPOINT_BYTES,
    JobCheckpoint,
    checkpoint_artifact,
    checkpoint_source,
    job_configuration_sha256,
    read_job_checkpoint,
    validate_checkpoint_artifact,
    validate_checkpoint_source,
    write_job_checkpoint,
)
from lingomux.model_records import ModelRecord
from lingomux.stages import StageEvidence, StageKind, StageRecord, StageState


def model_record() -> ModelRecord:
    return ModelRecord(
        role="translation",
        name="fixture-model",
        revision="0123456789abcdef",
        sha256="a" * 64,
        license="Apache-2.0",
    )


def checkpoint(source: Path, artifact: Path) -> JobCheckpoint:
    return JobCheckpoint(
        operation="embedded-subtitle-pipeline",
        configuration_sha256=job_configuration_sha256(
            {"source_language": "en", "target_language": "fa", "decode_seconds": 1.0}
        ),
        source=checkpoint_source(source),
        artifacts=[checkpoint_artifact(artifact, role="source-subtitle")],
        models=[model_record()],
        stages=[
            StageRecord(
                stage=StageKind.EXTRACT,
                attempt=1,
                state=StageState.COMPLETED,
                evidence=[
                    StageEvidence(
                        code="source-subtitle-check",
                        source="test fixture",
                        summary="Source subtitle passed fixture checks",
                    )
                ],
            )
        ],
    )


def test_job_checkpoint_round_trip_and_validation(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")
    expected = checkpoint(source, artifact)

    output = write_job_checkpoint(expected, tmp_path / "resume.json")
    loaded = read_job_checkpoint(output)

    assert loaded == expected
    assert validate_checkpoint_source(loaded.source, expected_path=source) == source
    assert validate_checkpoint_artifact(loaded.artifacts[0]) == artifact


def test_job_checkpoint_writer_replaces_state_transactionally(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    output = tmp_path / "resume.json"
    source.write_bytes(b"media")
    artifact.write_text("first", encoding="utf-8")
    write_job_checkpoint(checkpoint(source, artifact), output)
    artifact.write_text("second", encoding="utf-8")

    replacement = checkpoint(source, artifact)
    write_job_checkpoint(replacement, output)

    assert read_job_checkpoint(output) == replacement


def test_job_checkpoint_writer_cannot_replace_an_artifact(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.json"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="cannot replace an input"):
        write_job_checkpoint(checkpoint(source, artifact), artifact)

    assert artifact.read_text(encoding="utf-8") == "subtitle"


def test_job_checkpoint_rejects_active_stage(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")
    payload = checkpoint(source, artifact).model_dump()
    payload["stages"][0]["state"] = "running"

    with pytest.raises(ValidationError, match="completed or skipped"):
        JobCheckpoint.model_validate(payload)


def test_job_checkpoint_rejects_changed_source(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")
    record = checkpoint(source, artifact).source
    source.write_bytes(b"changed media")

    with pytest.raises(InvalidInputError, match="source file changed"):
        validate_checkpoint_source(record, expected_path=source)


def test_job_checkpoint_rejects_changed_artifact(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")
    record = checkpoint(source, artifact).artifacts[0]
    artifact.write_text("tampered", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="changed"):
        validate_checkpoint_artifact(record)


def test_job_checkpoint_rejects_oversized_input(tmp_path: Path) -> None:
    source = tmp_path / "resume.json"
    source.write_bytes(b"x" * (MAXIMUM_JOB_CHECKPOINT_BYTES + 1))

    with pytest.raises(InvalidInputError, match="cannot exceed"):
        read_job_checkpoint(source)


def test_job_configuration_hash_is_canonical() -> None:
    first = job_configuration_sha256({"target": "fa", "limits": {"cues": 10, "bytes": 20}})
    second = job_configuration_sha256({"limits": {"bytes": 20, "cues": 10}, "target": "fa"})

    assert first == second


def test_job_configuration_hash_rejects_non_json_data() -> None:
    with pytest.raises(InvalidInputError, match="finite JSON data"):
        job_configuration_sha256({"invalid": {1, 2, 3}})

    with pytest.raises(InvalidInputError, match="finite JSON data"):
        job_configuration_sha256({"invalid": float("nan")})


def test_job_checkpoint_reader_rejects_unknown_fields(tmp_path: Path) -> None:
    source = tmp_path / "film.mkv"
    artifact = tmp_path / "source.srt"
    output = tmp_path / "resume.json"
    source.write_bytes(b"media")
    artifact.write_text("subtitle", encoding="utf-8")
    payload = checkpoint(source, artifact).model_dump(mode="json")
    payload["unexpected"] = True
    output.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(InvalidInputError, match="schema version 1"):
        read_job_checkpoint(output)
