from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence

from lingomux.stages import (
    StageEvidence,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageProgress,
    StageRecord,
    StageResource,
    StageState,
)

StageRecordCallback = Callable[[StageRecord], None]


class StageJournal:
    def __init__(
        self,
        callback: StageRecordCallback | None = None,
        *,
        records: Sequence[StageRecord] = (),
    ) -> None:
        self._callback = callback
        restored = tuple(records)
        if any(
            record.state not in {StageState.COMPLETED, StageState.SKIPPED} for record in restored
        ):
            raise ValueError("Restored stage records must be completed or skipped")
        attempts = [(record.stage, record.attempt) for record in restored]
        if len(attempts) != len(set(attempts)):
            raise ValueError("Restored stage attempts must be unique")
        self._records = list(restored)
        self._active: StageRecord | None = None
        self._attempts = Counter[StageKind]()
        for record in restored:
            self._attempts[record.stage] = max(
                self._attempts[record.stage],
                record.attempt,
            )

    @property
    def active(self) -> StageRecord | None:
        return self._active

    @property
    def records(self) -> tuple[StageRecord, ...]:
        if self._active is None:
            return tuple(self._records)
        return (*self._records, self._active)

    def start(
        self,
        stage: StageKind,
        *,
        inputs: Sequence[StageResource] = (),
    ) -> StageRecord:
        if self._active is not None:
            raise ValueError(
                f"Cannot start {stage.value} while {self._active.stage.value} is running"
            )
        self._attempts[stage] += 1
        record = StageRecord(
            stage=stage,
            attempt=self._attempts[stage],
            state=StageState.RUNNING,
            inputs=inputs,
        )
        self._active = record
        self._notify(record)
        return record

    def report(
        self,
        *,
        current: int,
        total: int,
        unit: str,
        message: str | None = None,
    ) -> StageRecord:
        active = self._require_active()
        record = StageRecord.model_validate(
            {
                **active.model_dump(),
                "progress": [
                    *active.progress,
                    StageProgress(
                        current=current,
                        total=total,
                        unit=unit,
                        message=message,
                    ),
                ],
            }
        )
        self._active = record
        self._notify(record)
        return record

    def complete(
        self,
        *,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
    ) -> StageRecord:
        return self._finish(
            state=StageState.COMPLETED,
            outputs=outputs,
            evidence=evidence,
        )

    def fail(
        self,
        failure: StageFailure,
        *,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
    ) -> StageRecord:
        return self._finish(
            state=StageState.FAILED,
            outputs=outputs,
            evidence=evidence,
            failure=failure,
        )

    def cancel(
        self,
        *,
        code: str,
        message: str,
        recovery: str | None = None,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
    ) -> StageRecord:
        return self._finish(
            state=StageState.CANCELLED,
            outputs=outputs,
            evidence=evidence,
            failure=StageFailure(
                kind=StageFailureKind.CANCELLED,
                code=code,
                message=message,
                recovery=recovery,
            ),
        )

    def skip(
        self,
        stage: StageKind,
        *,
        inputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence],
    ) -> StageRecord:
        if self._active is not None:
            raise ValueError(
                f"Cannot skip {stage.value} while {self._active.stage.value} is running"
            )
        self._attempts[stage] += 1
        record = StageRecord(
            stage=stage,
            attempt=self._attempts[stage],
            state=StageState.SKIPPED,
            inputs=inputs,
            evidence=evidence,
        )
        self._records.append(record)
        self._notify(record)
        return record

    def _finish(
        self,
        *,
        state: StageState,
        outputs: Sequence[StageResource],
        evidence: Sequence[StageEvidence],
        failure: StageFailure | None = None,
    ) -> StageRecord:
        active = self._require_active()
        record = StageRecord.model_validate(
            {
                **active.model_dump(),
                "state": state,
                "outputs": outputs,
                "evidence": evidence,
                "failure": failure,
            }
        )
        self._records.append(record)
        self._active = None
        self._notify(record)
        return record

    def _require_active(self) -> StageRecord:
        if self._active is None:
            raise ValueError("No pipeline stage is running")
        return self._active

    def _notify(self, record: StageRecord) -> None:
        if self._callback is None:
            return
        try:
            self._callback(record)
        except Exception:
            return
