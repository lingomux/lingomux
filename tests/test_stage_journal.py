from __future__ import annotations

import pytest
from pydantic import ValidationError

from lingomux.stage_journal import StageJournal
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


def source_resource() -> StageResource:
    return StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
        location="source.mkv",
    )


def output_resource() -> StageResource:
    return StageResource(
        resource_id="target-subtitle",
        role="target",
        kind=StageResourceKind.SUBTITLE,
        location="target.fa.srt",
    )


def completion_evidence() -> StageEvidence:
    return StageEvidence(
        code="translation-integrity",
        source="translation checker",
        summary="Cue identifiers and timing were preserved",
        resource_id="target-subtitle",
    )


def test_stage_journal_records_running_progress_and_completion() -> None:
    journal = StageJournal()

    started = journal.start(StageKind.TRANSLATE, inputs=[source_resource()])
    running = journal.report(current=2, total=4, unit="cues")
    completed = journal.complete(
        outputs=[output_resource()],
        evidence=[completion_evidence()],
    )

    assert started.state is StageState.RUNNING
    assert running.progress[0].current == 2
    assert completed.state is StageState.COMPLETED
    assert completed.attempt == 1
    assert journal.active is None
    assert journal.records == (completed,)


def test_stage_journal_includes_active_record_in_snapshot() -> None:
    journal = StageJournal()
    active = journal.start(StageKind.INSPECT, inputs=[source_resource()])

    assert journal.active == active
    assert journal.records == (active,)


def test_stage_journal_increments_attempt_after_failure() -> None:
    journal = StageJournal()
    failure = StageFailure(
        kind=StageFailureKind.PROVIDER,
        code="provider-timeout",
        message="Provider timed out",
        retryable=True,
    )

    journal.start(StageKind.ACQUIRE, inputs=[source_resource()])
    failed = journal.fail(failure)
    retried = journal.start(StageKind.ACQUIRE, inputs=[source_resource()])

    assert failed.attempt == 1
    assert retried.attempt == 2
    assert journal.records == (failed, retried)


def test_stage_journal_records_cancellation() -> None:
    journal = StageJournal()
    journal.start(StageKind.TRANSCRIBE, inputs=[source_resource()])

    cancelled = journal.cancel(
        code="user-cancelled",
        message="The user cancelled transcription",
        recovery="Run the command again to restart transcription",
    )

    assert cancelled.state is StageState.CANCELLED
    assert cancelled.failure is not None
    assert cancelled.failure.kind is StageFailureKind.CANCELLED


def test_stage_journal_records_skipped_stage() -> None:
    journal = StageJournal()

    skipped = journal.skip(
        StageKind.ACQUIRE,
        inputs=[source_resource()],
        evidence=[
            StageEvidence(
                code="target-present",
                source="media inspection",
                summary="A checked target subtitle already exists",
                resource_id="source-media",
            )
        ],
    )

    assert skipped.state is StageState.SKIPPED
    assert journal.records == (skipped,)


def test_stage_journal_rejects_overlapping_transitions() -> None:
    journal = StageJournal()
    journal.start(StageKind.INSPECT, inputs=[source_resource()])

    with pytest.raises(ValueError, match="while inspect is running"):
        journal.start(StageKind.ACQUIRE)
    with pytest.raises(ValueError, match="while inspect is running"):
        journal.skip(StageKind.ACQUIRE, evidence=[completion_evidence()])


def test_stage_journal_requires_an_active_stage() -> None:
    journal = StageJournal()

    with pytest.raises(ValueError, match="No pipeline stage"):
        journal.report(current=1, total=1, unit="items")
    with pytest.raises(ValueError, match="No pipeline stage"):
        journal.complete(outputs=[output_resource()])


def test_stage_journal_delegates_progress_validation() -> None:
    journal = StageJournal()
    journal.start(StageKind.TRANSLATE, inputs=[source_resource()])
    journal.report(current=3, total=4, unit="cues")

    with pytest.raises(ValidationError, match="monotonic scale"):
        journal.report(current=2, total=4, unit="cues")


def test_stage_journal_callback_observes_each_transition() -> None:
    observed: list[StageState] = []
    journal = StageJournal(lambda record: observed.append(record.state))

    journal.start(StageKind.LINT, inputs=[output_resource()])
    journal.report(current=1, total=1, unit="documents")
    journal.complete(
        evidence=[
            StageEvidence(
                code="lint-passed",
                source="subtitle lint",
                summary="No blocking subtitle issues were found",
                resource_id="target-subtitle",
            )
        ]
    )

    assert observed == [StageState.RUNNING, StageState.RUNNING, StageState.COMPLETED]


def test_stage_journal_ignores_observer_failure() -> None:
    def fail_callback(record: object) -> None:
        del record
        raise RuntimeError("observer failure")

    journal = StageJournal(fail_callback)

    started = journal.start(StageKind.INSPECT, inputs=[source_resource()])

    assert started.state is StageState.RUNNING


def test_stage_journal_restores_completed_records() -> None:
    restored = StageRecord(
        stage=StageKind.INSPECT,
        attempt=1,
        state=StageState.COMPLETED,
        outputs=[output_resource()],
        evidence=[completion_evidence()],
    )
    journal = StageJournal(records=[restored])

    running = journal.start(StageKind.INSPECT)

    assert journal.records[0] == restored
    assert running.attempt == 2


def test_stage_journal_rejects_active_restore_records() -> None:
    active = StageRecord(
        stage=StageKind.INSPECT,
        attempt=1,
        state=StageState.RUNNING,
    )

    with pytest.raises(ValueError, match="completed or skipped"):
        StageJournal(records=[active])


def test_stage_journal_records_execution_measurements() -> None:
    ticks = iter((1_000_000_000, 1_005_123_999))
    journal = StageJournal(clock=lambda: next(ticks))
    journal.start(
        StageKind.TRANSLATE,
        inputs=[source_resource()],
        device="cuda:0",
    )

    completed = journal.complete(
        outputs=[output_resource()],
        cache_hit=True,
        peak_memory_bytes=65_536,
    )

    runtime = next(item for item in completed.evidence if item.code == "stage-runtime")
    values = {item.name: item.value for item in runtime.values}
    assert values == {
        "duration-us": 5_123,
        "device": "cuda:0",
        "cache-hit": True,
        "peak-memory-bytes": 65_536,
    }


def test_stage_journal_records_skipped_stage_measurements() -> None:
    journal = StageJournal()

    skipped = journal.skip(
        StageKind.ACQUIRE,
        inputs=[output_resource()],
        evidence=[completion_evidence()],
        cache_hit=True,
    )

    runtime = next(item for item in skipped.evidence if item.code == "stage-runtime")
    values = {item.name: item.value for item in runtime.values}
    assert values == {
        "duration-us": 0,
        "device": "none",
        "cache-hit": True,
    }
