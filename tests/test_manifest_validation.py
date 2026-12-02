import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.manifest import (
    JobManifest,
    JobStatus,
    ManifestPathMode,
    PipelineManifest,
    ToolRecord,
    artifact_record,
    write_job_manifest,
    write_manifest,
)
from lingomux.manifest_validation import verify_manifest
from lingomux.media.verify import VerificationIssue, VerificationReport
from lingomux.stages import (
    StageFailure,
    StageFailureKind,
    StageKind,
    StageRecord,
    StageState,
)

runner = CliRunner()


def manifest_fixture(
    input_path: Path,
    output_path: Path,
    *,
    path_mode: ManifestPathMode = ManifestPathMode.ABSOLUTE,
    path_salt: bytes | None = None,
    tools: list[ToolRecord] | None = None,
    verification: VerificationReport | None = None,
) -> PipelineManifest:
    return PipelineManifest(
        created_at="2026-07-20T00:00:00+00:00",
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
        path_privacy_mode=path_mode,
        decode_seconds=5,
        lingomux_version="0.1.0a1",
        python_version="3.11.0",
        operating_system="fixture-os",
        lint_error_count=0,
        lint_warning_count=0,
        translation_error_count=0,
        translation_warning_count=0,
        inputs=[
            artifact_record(
                input_path,
                role="input-media",
                include_hash=True,
                path_mode=path_mode,
                path_salt=path_salt,
            )
        ],
        outputs=[
            artifact_record(
                output_path,
                role="output-media",
                include_hash=True,
                path_mode=path_mode,
                path_salt=path_salt,
            )
        ],
        tools=tools or [ToolRecord(name="ffmpeg", required=True, available=True)],
        verification=verification
        or VerificationReport(input_stream_count=3, output_stream_count=4),
        steps=["inspect", "extract", "translate", "lint", "mux", "verify"],
    )


def artifact_files(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "source.mkv"
    output = tmp_path / "output.mkv"
    source.write_bytes(b"source media")
    output.write_bytes(b"output media")
    return source, output


def test_verify_manifest_checks_schema_artifacts_and_tools(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")

    report = verify_manifest(path)

    assert report.passed
    assert report.schema_version == "3"
    assert report.artifact_files_checked == 2
    assert report.artifact_hashes_checked == 2
    assert report.artifact_files_skipped == 0
    assert report.tool_records_checked == 1


def test_verify_manifest_detects_artifact_changes(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")
    output.write_bytes(b"changed output")

    report = verify_manifest(path)

    assert {issue.code for issue in report.issues} == {"artifact-size", "artifact-hash"}


def test_verify_manifest_resolves_relative_artifacts(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(
        manifest_fixture(source, output, path_mode=ManifestPathMode.RELATIVE),
        tmp_path / "job.json",
    )

    report = verify_manifest(path)

    assert report.passed
    assert report.artifact_files_checked == 2


def test_verify_manifest_skips_salted_artifact_paths(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(
        manifest_fixture(
            source,
            output,
            path_mode=ManifestPathMode.SALTED,
            path_salt=b"fixture salt",
        ),
        tmp_path / "job.json",
    )

    report = verify_manifest(path)

    assert report.passed
    assert report.artifact_files_checked == 0
    assert report.artifact_files_skipped == 2


def test_verify_manifest_rejects_schema_changes(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    manifest = manifest_fixture(source, output).model_dump(mode="json")
    manifest["schema_version"] = "4"
    path = tmp_path / "job.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    report = verify_manifest(path)

    assert {issue.code for issue in report.issues} == {"manifest-schema"}


def test_verify_manifest_accepts_failed_version_four_job(tmp_path: Path) -> None:
    failure = StageFailure(
        kind=StageFailureKind.EXTERNAL_TOOL,
        code="external-tool",
        message="The fixture tool failed",
        recovery="Run the tool check before starting a new job",
    )
    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture-job",
        status=JobStatus.FAILED,
        tools=[ToolRecord(name="fixture-tool", required=True, available=False)],
        stages=[
            StageRecord(
                stage=StageKind.TRANSCRIBE,
                state=StageState.FAILED,
                failure=failure,
            )
        ],
        failure=failure,
    )
    path = write_job_manifest(manifest, tmp_path / "failed-job.json")

    report = verify_manifest(path)

    assert report.passed
    assert report.schema_version == "4"
    assert report.tool_records_checked == 1


def test_verify_manifest_accepts_cancelled_version_four_job(tmp_path: Path) -> None:
    failure = StageFailure(
        kind=StageFailureKind.CANCELLED,
        code="user-cancelled",
        message="The fixture job was cancelled",
        recovery="Start a new job when the inputs are ready",
    )
    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture-job",
        status=JobStatus.CANCELLED,
        stages=[
            StageRecord(
                stage=StageKind.TRANSLATE,
                state=StageState.CANCELLED,
                failure=failure,
            )
        ],
        failure=failure,
    )
    path = write_job_manifest(manifest, tmp_path / "cancelled-job.json")

    report = verify_manifest(path)

    assert report.passed
    assert report.schema_version == "4"


def test_verify_manifest_rejects_inconsistent_version_four_status(tmp_path: Path) -> None:
    failure = StageFailure(
        kind=StageFailureKind.INVALID_INPUT,
        code="invalid-input",
        message="The fixture input failed",
        recovery="Correct the fixture input before retrying",
    )
    payload = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="fixture-job",
        status=JobStatus.FAILED,
        stages=[
            StageRecord(
                stage=StageKind.INSPECT,
                state=StageState.FAILED,
                failure=failure,
            )
        ],
        failure=failure,
    ).model_dump(mode="json")
    payload["status"] = "complete"
    path = tmp_path / "inconsistent-job.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    report = verify_manifest(path)

    assert {issue.code for issue in report.issues} == {"manifest-schema"}


def test_verify_manifest_reports_inconsistent_completion(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    manifest = manifest_fixture(
        source,
        output,
        tools=[ToolRecord(name="ffmpeg", required=True, available=False)],
        verification=VerificationReport(
            input_stream_count=3,
            output_stream_count=4,
            issues=[VerificationIssue(code="fixture", message="Fixture failure")],
        ),
    )
    path = write_manifest(manifest, tmp_path / "job.json")

    report = verify_manifest(path, verify_artifacts=False)

    assert {issue.code for issue in report.issues} == {"manifest-tools", "manifest-status"}
    assert report.artifact_files_checked == 0


def test_verify_manifest_command_passes_with_human_output(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")

    result = runner.invoke(app, ["verify-manifest", str(path)])

    assert result.exit_code == 0
    assert "schema     3" in result.stdout
    assert "artifacts  2 checked, 2 hashes, 0 skipped" in result.stdout
    assert "tools      1 checked" in result.stdout
    assert "result     passed" in result.stdout


@pytest.mark.parametrize(
    ("document", "issue_code"),
    [
        ("{", "manifest-json"),
        (json.dumps({"schema_version": "4"}), "manifest-schema"),
    ],
)
def test_verify_manifest_command_rejects_invalid_documents(
    tmp_path: Path,
    document: str,
    issue_code: str,
) -> None:
    path = tmp_path / "job.json"
    path.write_text(document, encoding="utf-8")

    result = runner.invoke(app, ["verify-manifest", str(path)])

    assert result.exit_code == 2
    assert f"error {issue_code}:" in result.stdout
    assert "result     failed" in result.stdout


def test_verify_manifest_command_reports_a_missing_artifact(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")
    output.unlink()

    result = runner.invoke(app, ["verify-manifest", str(path)])

    assert result.exit_code == 2
    assert "error artifact-missing: Artifact output-media is missing" in result.stdout
    assert "result     failed" in result.stdout


def test_verify_manifest_command_can_skip_artifacts(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")
    source.unlink()
    output.unlink()

    result = runner.invoke(
        app,
        ["verify-manifest", str(path), "--no-verify-artifacts"],
    )

    assert result.exit_code == 0
    assert "artifacts  0 checked, 0 hashes, 0 skipped" in result.stdout
    assert "result     passed" in result.stdout


def test_verify_manifest_command_writes_json(tmp_path: Path) -> None:
    source, output = artifact_files(tmp_path)
    path = write_manifest(manifest_fixture(source, output), tmp_path / "job.json")

    result = runner.invoke(app, ["verify-manifest", str(path), "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["passed"] is True
    assert payload["schema_version"] == "3"
    assert payload["artifact_files_checked"] == 2
    assert payload["artifact_hashes_checked"] == 2
    assert payload["issues"] == []
