import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.manifest import (
    ArtifactRecord,
    JobManifest,
    ManifestPathMode,
    PipelineManifest,
    ToolRecord,
    artifact_record,
    write_manifest,
)
from lingomux.manifest_migration import (
    MAXIMUM_MIGRATION_INPUT_BYTES,
    migrate_manifest_file,
    migrate_manifest_v3,
    read_manifest_v3,
)
from lingomux.manifest_validation import verify_manifest
from lingomux.media.verify import VerificationIssue, VerificationReport
from lingomux.stages import StageKind, StageState

runner = CliRunner()


def manifest_fixture(tmp_path: Path) -> PipelineManifest:
    source = tmp_path / "source.mkv"
    output = tmp_path / "output.mkv"
    source.write_bytes(b"source media")
    output.write_bytes(b"output media")
    return PipelineManifest(
        created_at="2026-12-12T10:00:00+00:00",
        operation="embedded-subtitle-pipeline",
        status="complete",
        source_kind="embedded-text",
        source_stream_index=2,
        source_language="en",
        target_language="fa",
        subtitle_title="Persian",
        subtitle_default=False,
        subtitle_forced=False,
        provider="ollama",
        model="fixture-model",
        prompt_version="ollama-subtitle-v2",
        response_schema_version="translation-result-v1",
        dialogue_register="natural dialogue",
        max_batch_cues=16,
        max_batch_characters=12_000,
        max_batch_bytes=48_000,
        context_cues=3,
        scene_gap_us=8_000_000,
        hash_media_streams=True,
        hash_artifacts=True,
        path_privacy_mode=ManifestPathMode.ABSOLUTE,
        decode_seconds=5,
        lingomux_version="0.1.0a1",
        python_version="3.12.0",
        operating_system="fixture-os",
        glossary_sha256="a" * 64,
        lint_error_count=0,
        lint_warning_count=2,
        translation_error_count=0,
        translation_warning_count=1,
        inputs=[artifact_record(source, role="input-media", include_hash=True)],
        outputs=[artifact_record(output, role="output-media", include_hash=True)],
        tools=[
            ToolRecord(name="ffmpeg", required=True, available=True, version="7.1"),
            ToolRecord(name="ffprobe", required=True, available=True, version="7.1"),
        ],
        verification=VerificationReport(
            input_stream_count=3,
            output_stream_count=4,
            subtitle_stream_index=3,
            subtitle_is_default=False,
            subtitle_is_forced=False,
            media_hashes_checked=2,
            decoded_seconds=5,
        ),
        steps=["inspect", "extract", "translate", "lint", "mux", "verify"],
    )


def evidence_values(manifest: JobManifest, stage_index: int) -> dict[str, object]:
    evidence = manifest.stages[stage_index].evidence[0]
    return {item.name: item.value for item in evidence.values}


def test_migrate_manifest_v3_preserves_valid_records(tmp_path: Path) -> None:
    source = manifest_fixture(tmp_path)

    migrated = migrate_manifest_v3(source)

    assert migrated.schema_version == "4"
    assert migrated.status == "complete"
    assert migrated.created_at == source.created_at
    assert migrated.operation == source.operation
    assert migrated.path_privacy_mode is source.path_privacy_mode
    assert migrated.inputs == source.inputs
    assert migrated.outputs == source.outputs
    assert migrated.tools == source.tools
    assert migrated.verification == source.verification
    assert migrated.models == ()
    assert [stage.stage for stage in migrated.stages] == [
        StageKind.INSPECT,
        StageKind.EXTRACT,
        StageKind.TRANSLATE,
        StageKind.LINT,
        StageKind.PACKAGE,
        StageKind.VERIFY,
        StageKind.PUBLISH,
    ]
    assert all(stage.state is StageState.COMPLETED for stage in migrated.stages)

    migration_values = evidence_values(migrated, -1)
    assert migration_values["source-schema-version"] == "3"
    assert migration_values["model-name"] == "fixture-model"
    assert migration_values["provider"] == "ollama"
    assert migration_values["glossary-sha256"] == "a" * 64
    assert migration_values["input-1-role"] == "input-media"
    assert migration_values["output-1-role"] == "output-media"


def test_migration_records_unknown_stage_and_runtime(tmp_path: Path) -> None:
    source = manifest_fixture(tmp_path).model_copy(update={"steps": ("custom-check",)})

    migrated = migrate_manifest_v3(source)

    assert migrated.stages[0].stage is StageKind.INSPECT
    assert evidence_values(migrated, 0)["original-step"] == "custom-check"
    runtime = migrated.stages[0].evidence[1]
    values = {item.name: item.value for item in runtime.values}
    assert runtime.code == "stage-runtime"
    assert values == {
        "duration-us": 0,
        "duration-known": False,
        "device": "legacy-manifest",
        "cache-hit": False,
    }


def test_migrate_manifest_file_writes_verifiable_output(tmp_path: Path) -> None:
    source_path = write_manifest(manifest_fixture(tmp_path), tmp_path / "legacy.json")
    output_path = tmp_path / "current.json"

    migrated = migrate_manifest_file(source_path, output_path)
    report = verify_manifest(output_path)

    assert migrated.schema_version == "4"
    assert report.passed
    assert report.schema_version == "4"
    assert report.artifact_files_checked == 2
    assert report.artifact_hashes_checked == 2


def test_migrate_manifest_file_keeps_relative_artifact_identity(tmp_path: Path) -> None:
    source = manifest_fixture(tmp_path)
    relative = source.model_copy(
        update={
            "path_privacy_mode": ManifestPathMode.RELATIVE,
            "inputs": (
                artifact_record(
                    tmp_path / "source.mkv",
                    role="input-media",
                    include_hash=True,
                    path_mode=ManifestPathMode.RELATIVE,
                ),
            ),
            "outputs": (
                artifact_record(
                    tmp_path / "output.mkv",
                    role="output-media",
                    include_hash=True,
                    path_mode=ManifestPathMode.RELATIVE,
                ),
            ),
        }
    )
    source_path = write_manifest(relative, tmp_path / "legacy.json")
    output_path = tmp_path / "current.json"

    migrate_manifest_file(source_path, output_path)

    assert verify_manifest(output_path).passed


def test_migrate_manifest_file_rejects_moved_relative_output(tmp_path: Path) -> None:
    source = manifest_fixture(tmp_path).model_copy(
        update={"path_privacy_mode": ManifestPathMode.RELATIVE}
    )
    source_path = write_manifest(source, tmp_path / "legacy.json")
    output_path = tmp_path / "other" / "current.json"

    with pytest.raises(InvalidInputError, match="must stay next to"):
        migrate_manifest_file(source_path, output_path)

    assert not output_path.exists()


def test_read_manifest_v3_accepts_utf8_bom(tmp_path: Path) -> None:
    payload = manifest_fixture(tmp_path).model_dump_json().encode("utf-8")
    source = tmp_path / "legacy.json"
    source.write_bytes(b"\xef\xbb\xbf" + payload)

    manifest = read_manifest_v3(source)

    assert manifest.schema_version == "3"


def test_read_manifest_v3_rejects_current_schema(tmp_path: Path) -> None:
    source = tmp_path / "current.json"
    source.write_text('{"schema_version":"4"}', encoding="utf-8")

    with pytest.raises(InvalidInputError, match="must use schema version 3"):
        read_manifest_v3(source)


def test_read_manifest_v3_rejects_oversized_input(tmp_path: Path) -> None:
    source = tmp_path / "large.json"
    source.write_bytes(b"{" + b" " * MAXIMUM_MIGRATION_INPUT_BYTES + b"}")

    with pytest.raises(InvalidInputError, match="cannot exceed"):
        read_manifest_v3(source)


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"status": "failed"}, "Only completed"),
        ({"lint_error_count": -1}, "negative quality count"),
        (
            {
                "verification": VerificationReport(
                    input_stream_count=3,
                    output_stream_count=3,
                    issues=[VerificationIssue(code="missing-track", message="track missing")],
                )
            },
            "failed media verification",
        ),
        (
            {"tools": (ToolRecord(name="ffmpeg", required=True, available=False),)},
            "unavailable required tools",
        ),
    ],
)
def test_migrate_manifest_v3_rejects_incomplete_records(
    tmp_path: Path,
    updates: dict[str, object],
    message: str,
) -> None:
    source = manifest_fixture(tmp_path).model_copy(update=updates)

    with pytest.raises(InvalidInputError, match=message):
        migrate_manifest_v3(source)


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        (
            {
                "tools": (
                    ToolRecord(name="ffmpeg", required=True, available=True),
                    ToolRecord(name="ffmpeg", required=True, available=True),
                )
            },
            "duplicate tool records",
        ),
        ({"steps": ("inspect", "inspect")}, "duplicate stage names"),
        (
            {
                "inputs": (ArtifactRecord(role="same", path="first", size_bytes=1),),
                "outputs": (ArtifactRecord(role="same", path="second", size_bytes=1),),
            },
            "duplicate artifact roles",
        ),
    ],
)
def test_migrate_manifest_v3_rejects_ambiguous_records(
    tmp_path: Path,
    updates: dict[str, object],
    message: str,
) -> None:
    source = manifest_fixture(tmp_path).model_copy(update=updates)

    with pytest.raises(InvalidInputError, match=message):
        migrate_manifest_v3(source)


def test_migrate_manifest_file_cannot_replace_source(tmp_path: Path) -> None:
    source = write_manifest(manifest_fixture(tmp_path), tmp_path / "legacy.json")
    original = source.read_bytes()

    with pytest.raises(InvalidInputError, match="cannot replace the source"):
        migrate_manifest_file(source, source, overwrite=True)

    assert source.read_bytes() == original


def test_migrate_manifest_file_preserves_existing_output(tmp_path: Path) -> None:
    source = write_manifest(manifest_fixture(tmp_path), tmp_path / "legacy.json")
    output = tmp_path / "current.json"
    output.write_text("keep this", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="already exists"):
        migrate_manifest_file(source, output)

    assert output.read_text(encoding="utf-8") == "keep this"


def test_migrate_manifest_command_reports_human_result(tmp_path: Path) -> None:
    source = write_manifest(manifest_fixture(tmp_path), tmp_path / "legacy.json")
    output = tmp_path / "current.json"

    result = runner.invoke(app, ["migrate-manifest", str(source), "-o", str(output)])

    assert result.exit_code == 0
    assert "schema     3 to 4" in result.stdout
    assert "result     migrated" in result.stdout
    assert output.is_file()


def test_migrate_manifest_command_writes_json(tmp_path: Path) -> None:
    source = write_manifest(manifest_fixture(tmp_path), tmp_path / "legacy.json")
    output = tmp_path / "current.json"

    result = runner.invoke(
        app,
        ["migrate-manifest", str(source), "-o", str(output), "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["from_schema_version"] == "3"
    assert payload["to_schema_version"] == "4"
    assert payload["stage_count"] == 7


def test_migrate_manifest_command_reports_invalid_source(tmp_path: Path) -> None:
    source = tmp_path / "current.json"
    output = tmp_path / "migrated.json"
    source.write_text('{"schema_version":"4"}', encoding="utf-8")

    result = runner.invoke(app, ["migrate-manifest", str(source), "-o", str(output)])

    assert result.exit_code == 1
    assert "error: Source manifest must use schema version 3" in result.stderr
    assert not output.exists()
