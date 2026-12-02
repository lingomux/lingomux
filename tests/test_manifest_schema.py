import jsonschema
import pytest

from lingomux.manifest import (
    JobManifest,
    JobStatus,
    PipelineManifest,
    ToolRecord,
    read_job_manifest_schema,
    read_manifest_schema,
)
from lingomux.media.verify import VerificationReport
from lingomux.stages import (
    StageEvidence,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageRecord,
    StageState,
)


def published_schema() -> dict[str, object]:
    return read_manifest_schema()


def manifest_fixture() -> PipelineManifest:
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
        decode_seconds=5,
        lingomux_version="0.1.0a1",
        python_version="3.11.0",
        operating_system="fixture-os",
        lint_error_count=0,
        lint_warning_count=0,
        translation_error_count=0,
        translation_warning_count=0,
        inputs=[],
        outputs=[],
        tools=[ToolRecord(name="ffmpeg", required=True, available=True)],
        verification=VerificationReport(input_stream_count=3, output_stream_count=4),
        steps=["inspect", "extract", "translate", "lint", "mux", "verify"],
    )


def job_manifest_fixture() -> JobManifest:
    return JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="embedded-subtitle-pipeline",
        status=JobStatus.COMPLETE,
        stages=[
            StageRecord(
                stage=StageKind.INSPECT,
                state=StageState.COMPLETED,
                evidence=[
                    StageEvidence(
                        code="source-plan",
                        source="fixture planner",
                        summary="Fixture source was accepted",
                    )
                ],
            )
        ],
    )


def test_published_manifest_schema_is_current() -> None:
    assert published_schema() == PipelineManifest.model_json_schema()


def test_published_job_manifest_schema_is_current() -> None:
    assert read_job_manifest_schema() == JobManifest.model_json_schema()


def test_published_manifest_schema_accepts_generated_manifest() -> None:
    schema = published_schema()
    jsonschema.Draft202012Validator.check_schema(schema)

    jsonschema.validate(
        manifest_fixture().model_dump(mode="json"),
        schema,
        cls=jsonschema.Draft202012Validator,
    )


def test_published_manifest_schema_rejects_another_version() -> None:
    payload = manifest_fixture().model_dump(mode="json")
    payload["schema_version"] = "4"

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            payload,
            published_schema(),
            cls=jsonschema.Draft202012Validator,
        )


def test_published_job_manifest_schema_accepts_terminal_failure() -> None:
    failure = StageFailure(
        kind=StageFailureKind.INVALID_INPUT,
        code="invalid-input",
        message="Fixture input was rejected",
        recovery="Correct the fixture input and start a new run",
    )
    manifest = JobManifest(
        created_at="2026-12-02T00:00:00+00:00",
        operation="embedded-subtitle-pipeline",
        status=JobStatus.FAILED,
        stages=[
            StageRecord(
                stage=StageKind.INSPECT,
                state=StageState.FAILED,
                failure=failure,
            )
        ],
        failure=failure,
    )

    jsonschema.validate(
        manifest.model_dump(mode="json"),
        read_job_manifest_schema(),
        cls=jsonschema.Draft202012Validator,
    )
