from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence

from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageProgress,
    StageRecord,
    StageResource,
    StageState,
)

StageRecordCallback = Callable[[StageRecord], None]
StageClock = Callable[[], int]


class StageJournal:
    def __init__(
        self,
        callback: StageRecordCallback | None = None,
        *,
        records: Sequence[StageRecord] = (),
        clock: StageClock = time.perf_counter_ns,
    ) -> None:
        self._callback = callback
        self._clock = clock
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
        self._active_started_ns: int | None = None
        self._active_device = "host"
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
        device: str = "host",
    ) -> StageRecord:
        if self._active is not None:
            raise ValueError(
                f"Cannot start {stage.value} while {self._active.stage.value} is running"
            )
        normalized_device = device.strip()
        if not normalized_device or normalized_device != device or "\n" in device or "\r" in device:
            raise ValueError("Stage device must be a trimmed single line")
        self._attempts[stage] += 1
        record = StageRecord(
            stage=stage,
            attempt=self._attempts[stage],
            state=StageState.RUNNING,
            inputs=inputs,
        )
        self._active = record
        self._active_started_ns = self._clock()
        self._active_device = normalized_device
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

    def measure_active(
        self,
        *,
        cache_hit: bool = False,
        peak_memory_bytes: int | None = None,
    ) -> StageEvidence:
        self._require_active()
        if peak_memory_bytes is not None and peak_memory_bytes < 0:
            raise ValueError("Stage peak memory cannot be negative")
        started_ns = self._active_started_ns
        if started_ns is None:
            raise RuntimeError("Active stage does not have a start time")
        duration_us = max(0, (self._clock() - started_ns) // 1_000)
        return _runtime_evidence(
            duration_us=duration_us,
            device=self._active_device,
            cache_hit=cache_hit,
            peak_memory_bytes=peak_memory_bytes,
        )

    def complete(
        self,
        *,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
        cache_hit: bool = False,
        peak_memory_bytes: int | None = None,
    ) -> StageRecord:
        return self._finish(
            state=StageState.COMPLETED,
            outputs=outputs,
            evidence=evidence,
            cache_hit=cache_hit,
            peak_memory_bytes=peak_memory_bytes,
        )

    def fail(
        self,
        failure: StageFailure,
        *,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
        cache_hit: bool = False,
        peak_memory_bytes: int | None = None,
    ) -> StageRecord:
        return self._finish(
            state=StageState.FAILED,
            outputs=outputs,
            evidence=evidence,
            failure=failure,
            cache_hit=cache_hit,
            peak_memory_bytes=peak_memory_bytes,
        )

    def cancel(
        self,
        *,
        code: str,
        message: str,
        recovery: str | None = None,
        outputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence] = (),
        cache_hit: bool = False,
        peak_memory_bytes: int | None = None,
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
            cache_hit=cache_hit,
            peak_memory_bytes=peak_memory_bytes,
        )

    def skip(
        self,
        stage: StageKind,
        *,
        inputs: Sequence[StageResource] = (),
        evidence: Sequence[StageEvidence],
        device: str = "none",
        cache_hit: bool = False,
    ) -> StageRecord:
        if self._active is not None:
            raise ValueError(
                f"Cannot skip {stage.value} while {self._active.stage.value} is running"
            )
        self._attempts[stage] += 1
        runtime = _runtime_evidence(
            duration_us=0,
            device=device,
            cache_hit=cache_hit,
            peak_memory_bytes=None,
        )
        record = StageRecord(
            stage=stage,
            attempt=self._attempts[stage],
            state=StageState.SKIPPED,
            inputs=inputs,
            evidence=(*evidence, runtime),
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
        cache_hit: bool,
        peak_memory_bytes: int | None,
    ) -> StageRecord:
        active = self._require_active()
        if any(item.code == "stage-runtime" for item in evidence):
            raise ValueError("stage-runtime evidence is reserved")
        runtime = self.measure_active(
            cache_hit=cache_hit,
            peak_memory_bytes=peak_memory_bytes,
        )
        record = StageRecord.model_validate(
            {
                **active.model_dump(),
                "state": state,
                "outputs": outputs,
                "evidence": (*evidence, runtime),
                "failure": failure,
            }
        )
        self._records.append(record)
        self._active = None
        self._active_started_ns = None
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


def _runtime_evidence(
    *,
    duration_us: int,
    device: str,
    cache_hit: bool,
    peak_memory_bytes: int | None,
) -> StageEvidence:
    values = [
        StageEvidenceValue(
            name="duration-us",
            value=duration_us,
            unit="microseconds",
        ),
        StageEvidenceValue(name="device", value=device),
        StageEvidenceValue(name="cache-hit", value=cache_hit),
    ]
    if peak_memory_bytes is not None:
        values.append(
            StageEvidenceValue(
                name="peak-memory-bytes",
                value=peak_memory_bytes,
                unit="bytes",
            )
        )
    return StageEvidence(
        code="stage-runtime",
        source="monotonic process clock",
        summary="Stage execution measurements",
        values=values,
    )
