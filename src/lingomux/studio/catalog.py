from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import cast

from pydantic import JsonValue
from typer._click.core import Parameter
from typer._click.types import (
    FloatParamType,
    FloatRange,
    IntParamType,
    IntRange,
    ParamType,
)
from typer._types import TyperChoice
from typer.core import TyperGroup, TyperOption
from typer.models import TyperPath

from lingomux.studio.models import (
    CommandDefinition,
    CommandField,
    CommandFieldKind,
    CommandValueKind,
)


def build_command_catalog(
    group: TyperGroup,
    *,
    excluded: frozenset[str] = frozenset(),
) -> tuple[CommandDefinition, ...]:
    definitions: list[CommandDefinition] = []
    for name, command in group.commands.items():
        if name in excluded or command.hidden:
            continue
        summary = (command.help or command.short_help or name).strip().split("\n\n", 1)[0]
        fields = tuple(_command_field(parameter) for parameter in command.params)
        definitions.append(CommandDefinition(name=name, summary=summary, fields=fields))
    return tuple(definitions)


def _command_field(parameter: Parameter) -> CommandField:
    field_kind = (
        CommandFieldKind.OPTION if isinstance(parameter, TyperOption) else CommandFieldKind.ARGUMENT
    )
    option = _preferred_option(parameter.opts) if isinstance(parameter, TyperOption) else None
    negative_options = parameter.secondary_opts if isinstance(parameter, TyperOption) else ()
    parameter_type: ParamType = parameter.type
    minimum = _numeric_bound(parameter_type, "min")
    maximum = _numeric_bound(parameter_type, "max")
    path_type = parameter_type if isinstance(parameter_type, TyperPath) else None
    choice_type = (
        cast(TyperChoice[object], parameter_type)
        if isinstance(parameter_type, TyperChoice)
        else None
    )
    choices = (
        tuple(_display_value(choice) for choice in choice_type.choices)
        if choice_type is not None
        else ()
    )
    name = parameter.name or "value"
    return CommandField(
        name=name,
        label=name.replace("_", " ").capitalize(),
        field_kind=field_kind,
        value_kind=_value_kind(parameter),
        help=(parameter.help or "") if isinstance(parameter, TyperOption) else "",
        required=parameter.required,
        default=_json_default(parameter.default),
        choices=choices,
        minimum=minimum,
        maximum=maximum,
        metavar=parameter.metavar,
        option=option,
        aliases=tuple(item for item in parameter.opts if item != option),
        negative_option=_preferred_option(negative_options),
        multiple=parameter.multiple,
        file_okay=path_type.file_okay if path_type is not None else True,
        directory_okay=path_type.dir_okay if path_type is not None else False,
        path_exists=path_type.exists if path_type is not None else False,
    )


def _value_kind(parameter: Parameter) -> CommandValueKind:
    if isinstance(parameter, TyperOption) and parameter.is_bool_flag:
        return CommandValueKind.BOOLEAN
    parameter_type: ParamType = parameter.type
    if isinstance(parameter_type, TyperPath):
        return CommandValueKind.PATH
    if isinstance(parameter_type, TyperChoice):
        return CommandValueKind.CHOICE
    if isinstance(parameter_type, IntParamType):
        return CommandValueKind.INTEGER
    if isinstance(parameter_type, FloatParamType):
        return CommandValueKind.FLOAT
    return CommandValueKind.TEXT


def _preferred_option(options: list[str] | tuple[str, ...]) -> str | None:
    if not options:
        return None
    return next((option for option in options if option.startswith("--")), options[0])


def _json_default(value: object) -> JsonValue:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Enum):
        return _display_value(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, tuple | list):
        sequence = cast(tuple[object, ...] | list[object], value)
        return [_json_sequence_item(item) for item in sequence]
    return str(value)


def _json_sequence_item(value: object) -> JsonValue:
    normalized = _json_default(value)
    if isinstance(normalized, list):
        return str(value)
    return normalized


def _display_value(value: object) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _numeric_bound(parameter_type: ParamType, name: str) -> int | float | None:
    if not isinstance(parameter_type, IntRange | FloatRange):
        return None
    return parameter_type.min if name == "min" else parameter_type.max
