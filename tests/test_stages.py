from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from lingomux.errors import (
    ExternalToolError,
    InvalidInputError,
    ProviderResponseError,
    RetryableProviderError,
)
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageProgress,
    StageRecord,
    StageResource,
    StageResourceKind,
    StageState,
    failure_from_exception,
)


def media_input() -> StageResource:
    return StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
        location="source.mkv",
        media_type="video/x-matroska",
        size_bytes=100,
        sha256="a" * 64,
    )


def subtitle_output() -> StageResource:
    return StageResource(
        resource_id="target-subtitle",
        role="target",
        kind=StageResourceKind.SUBTITLE,
        location="target.fa.srt",
        media_type="application/x-subrip",
        size_bytes=50,
    )


def test_stage_kind_covers_the_shared_pipeline_contract() -> None:
    assert {
        StageKind.INSPECT,
        StageKind.ACQUIRE,
        StageKind.TRANSCRIBE,
        StageKind.ALIGN,
        StageKind.TRANSLATE,
        StageKind.FIT,
        StageKind.LINT,
        StageKind.PACKAGE,
        StageKind.VERIFY,
    } <= set(StageKind)


def test_completed_stage_record_contains_typed_results() -> None:
    record = StageRecord(
        stage=StageKind.TRANSLATE,
        state=StageState.COMPLETED,
        inputs=[media_input()],
        outputs=[subtitle_output()],
        evidence=[
            StageEvidence(
                code="translation-integrity",
                source="translation checker",
                summary="Cue identifiers and timing were preserved",
                confidence=1,
                resource_id="target-subtitle",
                values=[StageEvidenceValue(name="cue-count", value=12, unit="cues")],
            )
        ],
        progress=[
            StageProgress(current=6, total=12, unit="cues"),
            StageProgress(current=12, total=12, unit="cues"),
        ],
    )

    assert isinstance(record.inputs, tuple)
    assert isinstance(record.outputs, tuple)
    assert isinstance(record.evidence, tuple)
    assert isinstance(record.evidence[0].values, tuple)
    assert isinstance(record.progress, tuple)
    assert record.model_dump(mode="json")["progress"][1]["current"] == 12


def test_failed_stage_requires_a_safe_failure_record() -> None:
    failure = StageFailure(
        kind=StageFailureKind.PROVIDER,
        code="provider-timeout",
        message="The subtitle provider did not respond",
        retryable=True,
        recovery="Retry after the provider delay",
    )
    record = StageRecord(
        stage=StageKind.ACQUIRE,
        state=StageState.FAILED,
        inputs=[media_input()],
        failure=failure,
    )

    assert record.failure == failure
    with pytest.raises(ValidationError, match="requires a failure"):
        StageRecord(stage=StageKind.ACQUIRE, state=StageState.FAILED)
    with pytest.raises(ValidationError, match="only failed or cancelled"):
        StageRecord(
            stage=StageKind.ACQUIRE,
            state=StageState.COMPLETED,
            failure=failure,
        )


def test_cancelled_stage_requires_cancellation_failure() -> None:
    with pytest.raises(ValidationError, match="cancellation failure"):
        StageRecord(
            stage=StageKind.TRANSCRIBE,
            state=StageState.CANCELLED,
            failure=StageFailure(
                kind=StageFailureKind.EXTERNAL_TOOL,
                code="process-stopped",
                message="The transcription process stopped",
            ),
        )
    with pytest.raises(ValidationError, match="cannot be retryable"):
        StageFailure(
            kind=StageFailureKind.CANCELLED,
            code="user-cancelled",
            message="The user cancelled the job",
            retryable=True,
        )


def test_pending_and_running_records_reject_results() -> None:
    with pytest.raises(ValidationError, match="pending stage"):
        StageRecord(
            stage=StageKind.INSPECT,
            state=StageState.PENDING,
            evidence=[
                StageEvidence(
                    code="media-probe",
                    source="ffprobe",
                    summary="Media was inspected",
                )
            ],
        )
    with pytest.raises(ValidationError, match="running stage"):
        StageRecord(
            stage=StageKind.PACKAGE,
            state=StageState.RUNNING,
            outputs=[subtitle_output()],
        )


def test_stage_record_rejects_invalid_references_and_duplicates() -> None:
    with pytest.raises(ValidationError, match="must reference"):
        StageRecord(
            stage=StageKind.VERIFY,
            state=StageState.COMPLETED,
            evidence=[
                StageEvidence(
                    code="decode-check",
                    source="ffmpeg",
                    summary="Output decoded",
                    resource_id="missing-output",
                )
            ],
        )
    with pytest.raises(ValidationError, match="resource IDs must be unique"):
        StageRecord(
            stage=StageKind.INSPECT,
            state=StageState.COMPLETED,
            outputs=[subtitle_output(), subtitle_output()],
        )


def test_completed_and_skipped_stages_require_results() -> None:
    with pytest.raises(ValidationError, match="requires output or evidence"):
        StageRecord(stage=StageKind.INSPECT, state=StageState.COMPLETED)
    with pytest.raises(ValidationError, match="requires evidence"):
        StageRecord(stage=StageKind.ACQUIRE, state=StageState.SKIPPED)


def test_stage_record_rejects_nonmonotonic_progress() -> None:
    with pytest.raises(ValidationError, match="monotonic scale"):
        StageRecord(
            stage=StageKind.TRANSCRIBE,
            state=StageState.RUNNING,
            progress=[
                StageProgress(current=8, total=10, unit="segments"),
                StageProgress(current=7, total=10, unit="segments"),
            ],
        )


@pytest.mark.parametrize(
    "value",
    [
        math.nan,
        math.inf,
        -math.inf,
        "two\nlines",
        "unsafe\x00value",
        "spoof\u202etext",
        "x" * 2_001,
    ],
)
def test_stage_evidence_rejects_unsafe_values(value: float | str) -> None:
    with pytest.raises(ValidationError):
        StageEvidenceValue(name="score", value=value)


def test_stage_models_reject_unknown_fields_and_mutation() -> None:
    resource = media_input()
    with pytest.raises(ValidationError):
        resource.role = "changed"
    with pytest.raises(ValidationError):
        StageResource.model_validate(
            {
                "resource_id": "source-media",
                "role": "source",
                "kind": "media",
                "secret": "unexpected",
            }
        )


@pytest.mark.parametrize(
    ("error", "kind", "code", "retryable"),
    [
        (
            InvalidInputError("bad input"),
            StageFailureKind.INVALID_INPUT,
            "invalid-input",
            False,
        ),
        (
            ProviderResponseError("bad provider data"),
            StageFailureKind.PROVIDER,
            "provider-response",
            False,
        ),
        (
            RetryableProviderError("provider unavailable"),
            StageFailureKind.PROVIDER,
            "provider-retryable",
            True,
        ),
        (
            ExternalToolError("ffmpeg failed"),
            StageFailureKind.EXTERNAL_TOOL,
            "external-tool",
            False,
        ),
    ],
)
def test_failure_from_exception_classifies_expected_errors(
    error: Exception,
    kind: StageFailureKind,
    code: str,
    retryable: bool,
) -> None:
    failure = failure_from_exception(error)

    assert failure.kind is kind
    assert failure.code == code
    assert failure.retryable is retryable
    assert str(error) in failure.message
    assert failure.recovery is not None


def test_failure_from_exception_hides_unexpected_error_details() -> None:
    failure = failure_from_exception(RuntimeError("private internal detail"))

    assert failure.kind is StageFailureKind.INTERNAL
    assert failure.code == "internal-error"
    assert "private internal detail" not in failure.message
    assert failure.recovery is not None
