from collections.abc import Sequence
from pathlib import Path
from types import MappingProxyType
from typing import assert_type, cast

import pytest
from pydantic import BaseModel, ValidationError
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.manifest import (
    ArtifactRecord,
    JobManifest,
    JobStatus,
    ManifestPathMode,
    PipelineManifest,
    ToolRecord,
    artifact_record,
    file_sha256,
    glossary_sha256,
    write_job_manifest,
    write_manifest,
)
from lingomux.media.verify import VerificationReport
from lingomux.model_records import ModelRecord
from lingomux.paths import promote_outputs
from lingomux.stages import (
    StageEvidence,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageRecord,
    StageResource,
    StageResourceKind,
    StageState,
)


def test_artifact_and_glossary_hashes(tmp_path: Path) -> None:
    artifact = tmp_path / "sample.txt"
    artifact.write_text("sample", encoding="utf-8")

    record = artifact_record(artifact, role="fixture", include_hash=True)

    assert record.size_bytes == 6
    assert record.sha256 == file_sha256(artifact)
    assert glossary_sha256({"Captain": "کاپیتان"}) is not None
    assert glossary_sha256(MappingProxyType({"Captain": "kapitan"})) is not None
    assert glossary_sha256({}) is None


@pytest.mark.parametrize(
    "model", [ArtifactRecord, ToolRecord, ModelRecord, PipelineManifest, JobManifest]
)
def test_manifest_models_reject_unknown_fields(model: type[BaseModel]) -> None:
    with pytest.raises(ValidationError, match="extra_field"):
        model.model_validate({"extra_field": True})


def test_pipeline_manifest_rejects_another_schema_version(tmp_path: Path) -> None:
    payload = manifest_fixture(tmp_path).model_dump()
    payload["schema_version"] = "4"

    with pytest.raises(ValidationError, match="schema_version"):
        PipelineManifest.model_validate(payload)


def test_pipeline_manifest_copies_and_freezes_collections(tmp_path: Path) -> None:
    manifest = manifest_fixture(tmp_path)
    payload = manifest.model_dump()
    input_values = [item.model_dump() for item in manifest.inputs]
    payload["inputs"] = input_values
    copied = PipelineManifest.model_validate(payload)
    input_values.clear()

    assert_type(manifest.inputs, Sequence[ArtifactRecord])
    assert len(copied.inputs) == 1
    with pytest.raises(AttributeError):
        cast(list[ArtifactRecord], manifest.inputs).clear()
    with pytest.raises(AttributeError):
        cast(list[ToolRecord], manifest.tools).append(manifest.tools[0])
    with pytest.raises(AttributeError):
        cast(list[str], manifest.steps).append("changed")


def test_pipeline_manifest_keeps_json_array_shapes(tmp_path: Path) -> None:
    manifest = manifest_fixture(tmp_path)
    payload = manifest.model_dump(mode="json")
    python_payload = manifest.model_dump()

    assert isinstance(payload["inputs"], list)
    assert isinstance(payload["outputs"], list)
    assert isinstance(payload["tools"], list)
    assert isinstance(payload["steps"], list)
    assert isinstance(python_payload["inputs"], list)


def test_job_manifest_requires_matching_terminal_failure() -> None:
    failure = StageFailure(
        kind=StageFailureKind.INVALID_INPUT,
        code="invalid-input",
        message="Fixture input was rejected",
        recovery="Correct the fixture input and start a new run",
    )
    failed_stage = StageRecord(
        stage=StageKind.INSPECT,
        state=StageState.FAILED,
        failure=failure,
    )

    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture",
        status=JobStatus.FAILED,
        stages=[failed_stage],
        failure=failure,
    )

    assert manifest.stages == (failed_stage,)
    with pytest.raises(ValidationError, match="recovery instructions"):
        JobManifest(
            created_at="2026-12-02T00:00:00+00:00",
            operation="fixture",
            status=JobStatus.FAILED,
            stages=[
                StageRecord(
                    stage=StageKind.INSPECT,
                    state=StageState.FAILED,
                    failure=StageFailure(
                        kind=StageFailureKind.INVALID_INPUT,
                        code="invalid-input",
                        message="Fixture input was rejected",
                    ),
                )
            ],
            failure=StageFailure(
                kind=StageFailureKind.INVALID_INPUT,
                code="invalid-input",
                message="Fixture input was rejected",
            ),
        )


def test_job_manifest_accepts_cancelled_stage_with_recovery() -> None:
    failure = StageFailure(
        kind=StageFailureKind.CANCELLED,
        code="user-cancelled",
        message="The fixture job was cancelled",
        recovery="Start a new run when the input is ready",
    )
    cancelled_stage = StageRecord(
        stage=StageKind.TRANSLATE,
        state=StageState.CANCELLED,
        failure=failure,
    )

    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture",
        status=JobStatus.CANCELLED,
        stages=[cancelled_stage],
        failure=failure,
    )

    assert manifest.status is JobStatus.CANCELLED
    assert manifest.failure == failure


def test_job_manifest_rejects_stage_resource_locations() -> None:
    with pytest.raises(ValidationError, match="cannot contain locations"):
        JobManifest(
            created_at="2026-12-02T00:00:00+00:00",
            operation="fixture",
            status=JobStatus.COMPLETE,
            stages=[
                StageRecord(
                    stage=StageKind.INSPECT,
                    state=StageState.COMPLETED,
                    inputs=[
                        StageResource(
                            resource_id="source-media",
                            role="source",
                            kind=StageResourceKind.MEDIA,
                            location="private-film-name.mkv",
                        )
                    ],
                    evidence=[
                        StageEvidence(
                            code="fixture-check",
                            source="fixture",
                            summary="Fixture input passed",
                        )
                    ],
                )
            ],
        )


def test_job_manifest_writes_version_four_document(tmp_path: Path) -> None:
    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture",
        status=JobStatus.COMPLETE,
        stages=[
            StageRecord(
                stage=StageKind.INSPECT,
                state=StageState.COMPLETED,
                evidence=[
                    StageEvidence(
                        code="fixture-check",
                        source="fixture",
                        summary="Fixture input passed",
                    )
                ],
            )
        ],
    )

    output = write_job_manifest(manifest, tmp_path / "job.json")

    document = output.read_text(encoding="utf-8")
    assert '"schema_version": "4"' in document
    assert '"status": "complete"' in document


def test_job_manifest_records_unique_model_roles() -> None:
    record = ModelRecord(
        role="translation",
        name="fixture/model",
        revision="revision-1",
        sha256="a" * 64,
        license="Apache-2.0",
    )
    stage = StageRecord(
        stage=StageKind.TRANSLATE,
        state=StageState.COMPLETED,
        evidence=[
            StageEvidence(
                code="translation-complete",
                source="fixture",
                summary="Fixture translation passed",
            )
        ],
    )

    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture",
        status=JobStatus.COMPLETE,
        models=[record],
        stages=[stage],
    )

    assert manifest.models == (record,)
    with pytest.raises(ValidationError, match="model roles must be unique"):
        JobManifest(
            created_at="2026-12-02T00:00:00+00:00",
            operation="fixture",
            status=JobStatus.COMPLETE,
            models=[record, record],
            stages=[stage],
        )


def test_artifact_can_record_a_final_path_for_staged_content(tmp_path: Path) -> None:
    staged = tmp_path / "staged.txt"
    final = tmp_path / "final.txt"
    staged.write_text("new content", encoding="utf-8")

    record = artifact_record(
        staged,
        role="output",
        include_hash=True,
        recorded_path=final,
    )

    assert record.path == str(final.resolve())
    assert record.size_bytes == len(b"new content")
    assert record.sha256 == file_sha256(staged)


def test_artifact_can_record_only_a_relative_name(tmp_path: Path) -> None:
    staged = tmp_path / "staged.txt"
    final = tmp_path / "private" / "final.txt"
    staged.write_text("new content", encoding="utf-8")

    record = artifact_record(
        staged,
        role="output",
        include_hash=False,
        recorded_path=final,
        path_mode=ManifestPathMode.RELATIVE,
    )

    assert record.path == "final.txt"
    assert str(tmp_path) not in record.path


def test_artifact_can_record_a_salted_path_identity(tmp_path: Path) -> None:
    artifact = tmp_path / "private-film-name.mkv"
    artifact.write_bytes(b"media")

    first = artifact_record(
        artifact,
        role="media",
        include_hash=False,
        path_mode=ManifestPathMode.SALTED,
        path_salt=b"first test salt",
    )
    repeated = artifact_record(
        artifact,
        role="media",
        include_hash=False,
        path_mode=ManifestPathMode.SALTED,
        path_salt=b"first test salt",
    )
    changed = artifact_record(
        artifact,
        role="media",
        include_hash=False,
        path_mode=ManifestPathMode.SALTED,
        path_salt=b"second test salt",
    )

    assert first.path == repeated.path
    assert first.path.startswith("sha256:")
    assert first.path != changed.path
    assert artifact.name not in first.path
    assert str(tmp_path) not in first.path


def test_artifact_generates_a_salt_when_none_is_supplied(tmp_path: Path) -> None:
    artifact = tmp_path / "private-film-name.mkv"
    artifact.write_bytes(b"media")

    first = artifact_record(
        artifact,
        role="media",
        include_hash=False,
        path_mode=ManifestPathMode.SALTED,
    )
    second = artifact_record(
        artifact,
        role="media",
        include_hash=False,
        path_mode=ManifestPathMode.SALTED,
    )

    assert first.path != second.path


def test_artifact_rejects_an_empty_path_salt(tmp_path: Path) -> None:
    artifact = tmp_path / "input.mkv"
    artifact.write_bytes(b"media")

    with pytest.raises(InvalidInputError, match="salt cannot be empty"):
        artifact_record(
            artifact,
            role="media",
            include_hash=False,
            path_mode=ManifestPathMode.SALTED,
            path_salt=b"",
        )


def test_artifact_rejects_an_unknown_path_mode(tmp_path: Path) -> None:
    artifact = tmp_path / "input.mkv"
    artifact.write_bytes(b"media")

    with pytest.raises(InvalidInputError, match="Unknown manifest path privacy mode"):
        artifact_record(
            artifact,
            role="media",
            include_hash=False,
            path_mode=cast(ManifestPathMode, "unknown"),
        )


@pytest.mark.parametrize("path_mode", [ManifestPathMode.ABSOLUTE, ManifestPathMode.RELATIVE])
def test_artifact_rejects_a_salt_for_a_nonsalted_mode(
    path_mode: ManifestPathMode,
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "input.mkv"
    artifact.write_bytes(b"media")

    with pytest.raises(InvalidInputError, match="requires salted privacy mode"):
        artifact_record(
            artifact,
            role="media",
            include_hash=False,
            path_mode=path_mode,
            path_salt=b"unused salt",
        )


def test_write_manifest_requires_explicit_overwrite(tmp_path: Path) -> None:
    manifest = manifest_fixture(tmp_path)
    output = tmp_path / "job.json"

    write_manifest(manifest, output)

    assert manifest.path_privacy_mode is ManifestPathMode.ABSOLUTE

    with pytest.raises(InvalidInputError, match="already exists"):
        write_manifest(manifest, output)


def test_write_manifest_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    manifest = manifest_fixture(tmp_path)
    output = tmp_path / "job.json"

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.manifest.promote_outputs", race_before_promotion)

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        write_manifest(manifest, output)

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_write_manifest_overwrite_replaces_an_existing_output(tmp_path: Path) -> None:
    manifest = manifest_fixture(tmp_path)
    output = tmp_path / "job.json"
    output.write_text("old manifest", encoding="utf-8")

    write_manifest(manifest, output, overwrite=True)

    assert '"status": "complete"' in output.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def manifest_fixture(tmp_path: Path) -> PipelineManifest:
    artifact = tmp_path / "input.txt"
    artifact.write_text("input", encoding="utf-8")
    return PipelineManifest(
        created_at="2026-07-20T00:00:00+00:00",
        operation="test",
        status="complete",
        source_kind="embedded-text",
        source_stream_index=2,
        source_language="en",
        target_language="fa",
        subtitle_title="Persian",
        subtitle_default=False,
        subtitle_forced=False,
        provider="test",
        model="test-model",
        dialogue_register="natural dialogue",
        max_batch_cues=16,
        context_cues=3,
        scene_gap_us=8_000_000,
        hash_media_streams=True,
        hash_artifacts=True,
        decode_seconds=5,
        lingomux_version="test",
        python_version="3.11.0",
        operating_system="Test OS",
        lint_error_count=0,
        lint_warning_count=0,
        translation_error_count=0,
        translation_warning_count=0,
        inputs=[artifact_record(artifact, role="input", include_hash=False)],
        outputs=[],
        tools=[ToolRecord(name="ffmpeg", required=True, available=True)],
        verification=VerificationReport(input_stream_count=1, output_stream_count=2),
        steps=["test"],
    )
