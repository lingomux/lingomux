from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

MAXIMUM_PROGRESS_MESSAGE_CHARACTERS = 240


class PipelineStage(StrEnum):
    INSPECT = "inspect"
    EXTRACT = "extract"
    TRANSCRIBE = "transcribe"
    TRANSLATE = "translate"
    LINT = "lint"
    MUX = "mux"
    VERIFY = "verify"
    PUBLISH = "publish"


class ProgressState(StrEnum):
    STARTED = "started"
    COMPLETED = "completed"
    FAILED = "failed"


class ProgressEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: PipelineStage
    state: ProgressState
    message: str = Field(min_length=1, max_length=MAXIMUM_PROGRESS_MESSAGE_CHARACTERS)


ProgressCallback = Callable[[ProgressEvent], None]


def emit_progress(
    callback: ProgressCallback | None,
    *,
    stage: PipelineStage,
    state: ProgressState,
    message: str,
) -> None:
    if callback is None:
        return
    event = ProgressEvent(stage=stage, state=state, message=message)
    try:
        callback(event)
    except Exception:
        return
