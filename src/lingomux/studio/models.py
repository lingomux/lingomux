from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, field_serializer


class _FrozenJsonMapping(Mapping[str, JsonValue]):
    __slots__ = ("_values",)

    def __init__(self, values: Mapping[str, JsonValue]) -> None:
        self._values = dict(values)

    def __getitem__(self, key: str) -> JsonValue:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _freeze_json_value(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        frozen = _FrozenJsonMapping({key: _freeze_json_value(item) for key, item in value.items()})
        return cast(JsonValue, frozen)
    if isinstance(value, list):
        return cast(JsonValue, tuple(_freeze_json_value(item) for item in value))
    return value


def _freeze_json_mapping(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    return _FrozenJsonMapping({key: _freeze_json_value(item) for key, item in value.items()})


def _serialize_json_value(value: JsonValue) -> JsonValue:
    if isinstance(value, Mapping):
        serialized = {
            str(key): _serialize_json_value(item)
            for key, item in cast(Mapping[object, JsonValue], value).items()
        }
        return cast(JsonValue, serialized)
    if isinstance(value, tuple):
        return cast(
            JsonValue,
            [_serialize_json_value(item) for item in cast(tuple[JsonValue, ...], value)],
        )
    return value


ImmutableJsonValue = Annotated[JsonValue, AfterValidator(_freeze_json_value)]
ImmutableJsonMapping = Annotated[Mapping[str, JsonValue], AfterValidator(_freeze_json_mapping)]


class CommandFieldKind(StrEnum):
    ARGUMENT = "argument"
    OPTION = "option"


class CommandValueKind(StrEnum):
    BOOLEAN = "boolean"
    CHOICE = "choice"
    FLOAT = "float"
    INTEGER = "integer"
    PATH = "path"
    TEXT = "text"


class ShellKind(StrEnum):
    CMD = "cmd"
    POSIX = "posix"
    POWERSHELL = "powershell"


class StudioRiskKind(StrEnum):
    BROWSER_LAUNCH = "browser_launch"
    IN_PLACE_EDIT = "in_place_edit"
    MODEL_DOWNLOAD = "model_download"
    NETWORK_ACCESS = "network_access"
    OVERWRITE = "overwrite"


class CommandRisk(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: StudioRiskKind
    title: str = Field(min_length=1, max_length=100)
    detail: str = Field(min_length=1, max_length=500)
    trigger_field: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*$")
    trigger_value: ImmutableJsonValue = True

    @field_serializer("trigger_value")
    def serialize_trigger_value(self, value: JsonValue) -> JsonValue:
        return _serialize_json_value(value)


class CommandField(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=100)
    field_kind: CommandFieldKind
    value_kind: CommandValueKind
    help: str = Field(default="", max_length=2_000)
    required: bool = False
    default: ImmutableJsonValue = None
    choices: tuple[str, ...] = ()
    minimum: int | float | None = None
    maximum: int | float | None = None
    metavar: str | None = Field(default=None, max_length=100)
    option: str | None = Field(default=None, pattern=r"^--?[a-zA-Z0-9][a-zA-Z0-9-]*$")
    aliases: tuple[str, ...] = ()
    negative_option: str | None = Field(
        default=None,
        pattern=r"^--?[a-zA-Z0-9][a-zA-Z0-9-]*$",
    )
    multiple: bool = False
    file_okay: bool = True
    directory_okay: bool = False
    path_exists: bool = False
    suffixes: tuple[str, ...] = ()

    @field_serializer("default")
    def serialize_default(self, value: JsonValue) -> JsonValue:
        return _serialize_json_value(value)


class CommandDefinition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    summary: str = Field(min_length=1, max_length=500)
    fields: tuple[CommandField, ...] = ()
    risks: tuple[CommandRisk, ...] = ()
    capabilities: tuple[str, ...] = ()


class CommandRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    command: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    values: ImmutableJsonMapping = Field(default_factory=dict, validate_default=True)
    shell: ShellKind = ShellKind.POWERSHELL

    @field_serializer("values")
    def serialize_values(self, value: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
        return {key: _serialize_json_value(item) for key, item in value.items()}


class CommandPreview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    command: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    arguments: tuple[str, ...]
    shell: ShellKind
    rendered: str = Field(min_length=1, max_length=100_000)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class StudioJobRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    operation: CommandRequest
    acknowledged_risks: tuple[StudioRiskKind, ...] = ()


class StudioArtifact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(min_length=1, max_length=32_768)
    name: str = Field(min_length=1, max_length=1_024)
    size_bytes: int = Field(ge=0)
    suffix: str = Field(default="", max_length=100)
    device: int = Field(ge=0)
    file_id: int = Field(ge=0)
    modified_ns: int = Field(ge=0)


class StudioSubtitleKind(StrEnum):
    BITMAP = "bitmap"
    TEXT = "text"
    UNKNOWN = "unknown"


class StudioMediaStream(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    index: int = Field(ge=0)
    kind: str = Field(min_length=1, max_length=100)
    codec: str = Field(min_length=1, max_length=100)
    language: str = Field(min_length=1, max_length=100)
    title: str | None = Field(default=None, max_length=500)
    is_default: bool = False
    is_forced: bool = False
    subtitle_kind: StudioSubtitleKind | None = None
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    channels: int | None = Field(default=None, gt=0)
    channel_layout: str | None = Field(default=None, max_length=100)


class StudioMediaInspection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(min_length=1, max_length=32_768)
    format_name: str = Field(min_length=1, max_length=500)
    duration_seconds: float | None = Field(default=None, ge=0)
    streams: tuple[StudioMediaStream, ...]


class StudioJobSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: JobStatus
    operation: CommandRequest
    preview: CommandPreview
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    exit_code: int | None = None
    stdout: str = Field(default="", max_length=1_000_000)
    stderr: str = Field(default="", max_length=1_000_000)
    output_truncated: bool = False
    failure: str | None = Field(default=None, max_length=2_000)
    artifacts: tuple[StudioArtifact, ...] = ()


class StudioSession(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    csrf_token: str = Field(min_length=32, max_length=200)


class StudioStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = Field(min_length=1, max_length=100)
    workspace: Path
    capabilities: tuple[ImmutableJsonValue, ...] = ()

    @field_serializer("capabilities")
    def serialize_capabilities(self, value: tuple[JsonValue, ...]) -> list[JsonValue]:
        return [_serialize_json_value(item) for item in value]
