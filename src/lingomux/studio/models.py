from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue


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


class CommandField(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=100)
    field_kind: CommandFieldKind
    value_kind: CommandValueKind
    help: str = Field(default="", max_length=2_000)
    required: bool = False
    default: JsonValue = None
    choices: tuple[str, ...] = ()
    option: str | None = Field(default=None, pattern=r"^--?[a-zA-Z0-9][a-zA-Z0-9-]*$")
    negative_option: str | None = Field(
        default=None,
        pattern=r"^--?[a-zA-Z0-9][a-zA-Z0-9-]*$",
    )
    multiple: bool = False
    file_okay: bool = True
    directory_okay: bool = False


class CommandDefinition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    summary: str = Field(min_length=1, max_length=500)
    fields: tuple[CommandField, ...] = ()


class CommandRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    command: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    values: dict[str, JsonValue] = Field(default_factory=dict)
    shell: ShellKind = ShellKind.POWERSHELL
