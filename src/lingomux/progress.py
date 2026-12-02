from __future__ import annotations

import unicodedata
from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from lingomux.stages import StageFailure, StageKind

MAXIMUM_PROGRESS_MESSAGE_CHARACTERS = 240


class PipelineStage(StrEnum):
    INSPECT = "inspect"
    ACQUIRE = "acquire"
    EXTRACT = "extract"
    TRANSCRIBE = "transcribe"
    ALIGN = "align"
    TRANSLATE = "translate"
    FIT = "fit"
    LINT = "lint"
    PACKAGE = "package"
    MUX = "mux"
    VERIFY = "verify"
    PUBLISH = "publish"


class ProgressState(StrEnum):
    STARTED = "started"
    PROGRESS = "progress"
    WARNING = "warning"
    COMPLETED = "completed"
    FAILED = "failed"


class ProgressEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: PipelineStage
    state: ProgressState
    message: str = Field(min_length=1, max_length=MAXIMUM_PROGRESS_MESSAGE_CHARACTERS)
    current: int | None = Field(default=None, ge=0)
    total: int | None = Field(default=None, gt=0)
    failure: StageFailure | None = None

    @computed_field
    @property
    def stage_kind(self) -> StageKind:
        return pipeline_stage_kind(self.stage)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or any(
            unicodedata.category(character) in {"Cc", "Zl", "Zp"} for character in normalized
        ):
            raise ValueError("progress message must be a trimmed single line")
        return normalized

    @model_validator(mode="after")
    def validate_units(self) -> ProgressEvent:
        if (self.current is None) != (self.total is None):
            raise ValueError("progress current and total must be supplied together")
        if self.current is not None and self.total is not None and self.current > self.total:
            raise ValueError("progress current cannot exceed total")
        if self.state is not ProgressState.PROGRESS and self.current is not None:
            raise ValueError("progress units require the progress state")
        if self.state is ProgressState.FAILED and self.failure is None:
            raise ValueError("failed progress event requires a failure record")
        if self.state is not ProgressState.FAILED and self.failure is not None:
            raise ValueError("failure record requires the failed progress state")
        return self


ProgressCallback = Callable[[ProgressEvent], None]


def emit_progress(
    callback: ProgressCallback | None,
    *,
    stage: PipelineStage,
    state: ProgressState,
    message: str,
    current: int | None = None,
    total: int | None = None,
    failure: StageFailure | None = None,
) -> None:
    if callback is None:
        return
    event = ProgressEvent(
        stage=stage,
        state=state,
        message=message,
        current=current,
        total=total,
        failure=failure,
    )
    try:
        callback(event)
    except Exception:
        return


def pipeline_stage_kind(stage: PipelineStage) -> StageKind:
    if stage is PipelineStage.MUX:
        return StageKind.PACKAGE
    return StageKind(stage.value)
