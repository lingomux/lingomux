from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, TypeAlias, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from lingomux.errors import (
    BIDI_CONTROLS,
    ExternalToolError,
    InvalidInputError,
    ProviderResponseError,
    RetryableProviderError,
    sanitize_external_text,
)

STAGE_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._:-][a-z0-9]+)*$")
SHA256_DIGEST = re.compile(r"^[0-9a-f]{64}$")
MEDIA_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")

SequenceItem = TypeVar("SequenceItem")
EvidenceScalar: TypeAlias = bool | int | float | str


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


def _trim_single_line(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized or any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"} or character in BIDI_CONTROLS
        for character in normalized
    ):
        raise ValueError(f"{label} must be a trimmed single line")
    return normalized


class StageKind(StrEnum):
    INSPECT = "inspect"
    ACQUIRE = "acquire"
    EXTRACT = "extract"
    TRANSCRIBE = "transcribe"
    ALIGN = "align"
    TRANSLATE = "translate"
    FIT = "fit"
    LINT = "lint"
    PACKAGE = "package"
    VERIFY = "verify"
    PUBLISH = "publish"


class StageState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class StageResourceKind(StrEnum):
    MEDIA = "media"
    AUDIO = "audio"
    SUBTITLE = "subtitle"
    IMAGE = "image"
    METADATA = "metadata"
    PROVIDER_RESULT = "provider-result"
    MANIFEST = "manifest"


class StageFailureKind(StrEnum):
    INVALID_INPUT = "invalid-input"
    PROVIDER = "provider"
    EXTERNAL_TOOL = "external-tool"
    CANCELLED = "cancelled"
    INTERNAL = "internal"


class StageResource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    resource_id: str = Field(pattern=STAGE_IDENTIFIER.pattern, max_length=100)
    role: str = Field(pattern=STAGE_IDENTIFIER.pattern, max_length=100)
    kind: StageResourceKind
    location: str | None = Field(default=None, min_length=1, max_length=32_768)
    media_type: str | None = Field(default=None, max_length=100)
    size_bytes: int | None = Field(default=None, ge=0)
    sha256: str | None = Field(default=None, pattern=SHA256_DIGEST.pattern)

    @field_validator("location")
    @classmethod
    def validate_location(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _trim_single_line(value, label="stage resource location")

    @field_validator("media_type")
    @classmethod
    def validate_media_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().casefold()
        if MEDIA_TYPE.fullmatch(normalized) is None:
            raise ValueError("stage resource media type must use the type/subtype format")
        return normalized


class StageEvidenceValue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=STAGE_IDENTIFIER.pattern, max_length=100)
    value: EvidenceScalar
    unit: str | None = Field(default=None, min_length=1, max_length=50)

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: EvidenceScalar) -> EvidenceScalar:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("stage evidence values must be finite")
        if isinstance(value, str):
            normalized = _trim_single_line(value, label="stage evidence value")
            if len(normalized) > 2_000:
                raise ValueError("stage evidence string value cannot exceed 2000 characters")
            return normalized
        return value

    @field_validator("unit")
    @classmethod
    def validate_unit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _trim_single_line(value, label="stage evidence unit")


ImmutableEvidenceValues = Annotated[Sequence[StageEvidenceValue], AfterValidator(_freeze_sequence)]


class StageEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str = Field(pattern=STAGE_IDENTIFIER.pattern, max_length=100)
    source: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1_000)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    resource_id: str | None = Field(
        default=None,
        pattern=STAGE_IDENTIFIER.pattern,
        max_length=100,
    )
    values: ImmutableEvidenceValues = Field(default_factory=tuple, validate_default=True)

    @field_validator("source", "summary")
    @classmethod
    def validate_text(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "text")
        return _trim_single_line(value, label=f"stage evidence {field_name}")

    @model_validator(mode="after")
    def reject_duplicate_values(self) -> StageEvidence:
        names = [item.name for item in self.values]
        if len(names) != len(set(names)):
            raise ValueError("stage evidence value names must be unique")
        return self

    @field_serializer("values")
    def serialize_values(self, value: Sequence[StageEvidenceValue]) -> list[StageEvidenceValue]:
        return list(value)


class StageProgress(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    current: int = Field(ge=0)
    total: int = Field(gt=0)
    unit: str = Field(min_length=1, max_length=50)
    message: str | None = Field(default=None, min_length=1, max_length=240)

    @field_validator("unit")
    @classmethod
    def validate_unit(cls, value: str) -> str:
        return _trim_single_line(value, label="stage progress unit")

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _trim_single_line(value, label="stage progress message")

    @model_validator(mode="after")
    def validate_position(self) -> StageProgress:
        if self.current > self.total:
            raise ValueError("stage progress current cannot exceed total")
        return self


class StageFailure(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: StageFailureKind
    code: str = Field(pattern=STAGE_IDENTIFIER.pattern, max_length=100)
    message: str = Field(min_length=1, max_length=2_000)
    retryable: bool = False
    recovery: str | None = Field(default=None, min_length=1, max_length=2_000)

    @field_validator("message", "recovery")
    @classmethod
    def validate_text(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "text")
        return _trim_single_line(value, label=f"stage failure {field_name}")

    @model_validator(mode="after")
    def validate_cancellation(self) -> StageFailure:
        if self.kind is StageFailureKind.CANCELLED and self.retryable:
            raise ValueError("cancelled stage failure cannot be retryable")
        return self


ImmutableStageResources = Annotated[Sequence[StageResource], AfterValidator(_freeze_sequence)]
ImmutableStageEvidence = Annotated[Sequence[StageEvidence], AfterValidator(_freeze_sequence)]
ImmutableStageProgress = Annotated[Sequence[StageProgress], AfterValidator(_freeze_sequence)]


class StageRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: StageKind
    attempt: int = Field(default=1, ge=1, le=100)
    state: StageState
    inputs: ImmutableStageResources = Field(default_factory=tuple, validate_default=True)
    outputs: ImmutableStageResources = Field(default_factory=tuple, validate_default=True)
    evidence: ImmutableStageEvidence = Field(default_factory=tuple, validate_default=True)
    progress: ImmutableStageProgress = Field(default_factory=tuple, validate_default=True)
    failure: StageFailure | None = None

    @model_validator(mode="after")
    def validate_state(self) -> StageRecord:
        if self.state in {StageState.FAILED, StageState.CANCELLED}:
            if self.failure is None:
                raise ValueError("failed or cancelled stage record requires a failure")
        elif self.failure is not None:
            raise ValueError("only failed or cancelled stage record can contain a failure")
        if self.state is StageState.CANCELLED and self.failure is not None:
            if self.failure.kind is not StageFailureKind.CANCELLED:
                raise ValueError("cancelled stage record requires a cancellation failure")
        if self.state is StageState.PENDING and (self.outputs or self.evidence or self.progress):
            raise ValueError("pending stage record cannot contain results or progress")
        if self.state is StageState.RUNNING and self.outputs:
            raise ValueError("running stage record cannot contain final outputs")
        if self.state is StageState.COMPLETED and not (self.outputs or self.evidence):
            raise ValueError("completed stage record requires output or evidence")
        if self.state is StageState.SKIPPED and not self.evidence:
            raise ValueError("skipped stage record requires evidence")
        self._reject_duplicate_resources()
        self._reject_duplicate_evidence()
        self._validate_progress_order()
        return self

    def _reject_duplicate_resources(self) -> None:
        for label, resources in (("input", self.inputs), ("output", self.outputs)):
            identifiers = [item.resource_id for item in resources]
            if len(identifiers) != len(set(identifiers)):
                raise ValueError(f"stage {label} resource IDs must be unique")

    def _reject_duplicate_evidence(self) -> None:
        codes = [item.code for item in self.evidence]
        if len(codes) != len(set(codes)):
            raise ValueError("stage evidence codes must be unique")
        resources = {item.resource_id for item in (*self.inputs, *self.outputs)}
        if any(item.resource_id not in resources for item in self.evidence if item.resource_id):
            raise ValueError("stage evidence must reference an input or output resource")

    def _validate_progress_order(self) -> None:
        previous: StageProgress | None = None
        for item in self.progress:
            if previous is not None and (
                item.unit != previous.unit
                or item.total != previous.total
                or item.current < previous.current
            ):
                raise ValueError("stage progress samples must use one monotonic scale")
            previous = item

    @field_serializer("inputs", "outputs", "evidence", "progress")
    def serialize_sequences(self, value: Sequence[object]) -> list[object]:
        return list(value)


def failure_from_exception(error: Exception) -> StageFailure:
    if isinstance(error, RetryableProviderError):
        return StageFailure(
            kind=StageFailureKind.PROVIDER,
            code="provider-retryable",
            message=_safe_error_message(error, fallback="The provider request failed"),
            retryable=True,
            recovery="Retry this stage after the provider becomes available",
        )
    if isinstance(error, ProviderResponseError):
        return StageFailure(
            kind=StageFailureKind.PROVIDER,
            code="provider-response",
            message=_safe_error_message(error, fallback="The provider response was rejected"),
            recovery="Check the provider settings and response contract before retrying",
        )
    if isinstance(error, ExternalToolError):
        return StageFailure(
            kind=StageFailureKind.EXTERNAL_TOOL,
            code="external-tool",
            message=_safe_error_message(error, fallback="An external tool failed"),
            recovery="Run lingomux doctor, correct the tool problem, then retry",
        )
    if isinstance(error, InvalidInputError):
        return StageFailure(
            kind=StageFailureKind.INVALID_INPUT,
            code="invalid-input",
            message=_safe_error_message(error, fallback="The stage input was rejected"),
            recovery="Correct the rejected input and start a new run",
        )
    return StageFailure(
        kind=StageFailureKind.INTERNAL,
        code="internal-error",
        message="The stage stopped because of an internal error",
        recovery="Keep the safe error code and report the failure with local logs",
    )


def _safe_error_message(error: Exception, *, fallback: str) -> str:
    message = sanitize_external_text(str(error), limit=2_000)
    return message or fallback
