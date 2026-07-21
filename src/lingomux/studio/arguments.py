from __future__ import annotations

import math
import re
from collections.abc import Sequence
from urllib.parse import urlsplit

from pydantic import JsonValue

from lingomux.errors import InvalidInputError
from lingomux.studio.models import (
    CommandDefinition,
    CommandField,
    CommandFieldKind,
    CommandRequest,
    CommandValueKind,
)

INTEGER_PATTERN = re.compile(r"^-?[0-9]+$")


def build_command_arguments(
    catalog: Sequence[CommandDefinition],
    request: CommandRequest,
) -> tuple[str, ...]:
    definition = next((item for item in catalog if item.name == request.command), None)
    if definition is None:
        raise InvalidInputError(f"Unknown studio command: {request.command}")
    fields = {field.name: field for field in definition.fields}
    unknown = sorted(request.values.keys() - fields.keys())
    if unknown:
        raise InvalidInputError(f"Unknown fields for {request.command}: {', '.join(unknown)}")

    arguments = [definition.name]
    for field in definition.fields:
        supplied = request.values.get(field.name)
        if _missing(supplied):
            if field.required:
                raise InvalidInputError(f"{field.label} is required")
            continue
        arguments.extend(_field_arguments(field, supplied))
    return tuple(arguments)


def _field_arguments(field: CommandField, value: JsonValue) -> tuple[str, ...]:
    if field.value_kind is CommandValueKind.BOOLEAN:
        return _boolean_arguments(field, value)
    if value == field.default and field.field_kind is CommandFieldKind.OPTION:
        return ()
    values = _multiple_values(field, value)
    rendered = tuple(_scalar_value(field, item) for item in values)
    if field.field_kind is CommandFieldKind.ARGUMENT:
        if field.value_kind is CommandValueKind.PATH:
            return tuple(_safe_positional_path(item) for item in rendered)
        return rendered
    if field.option is None:
        raise InvalidInputError(f"{field.label} has no command option")
    return tuple(part for item in rendered for part in (field.option, item))


def _boolean_arguments(field: CommandField, value: JsonValue) -> tuple[str, ...]:
    if not isinstance(value, bool):
        raise InvalidInputError(f"{field.label} must be true or false")
    if value == field.default:
        return ()
    option = field.option if value else field.negative_option
    if option is None:
        raise InvalidInputError(f"{field.label} cannot be set to {str(value).lower()}")
    return (option,)


def _multiple_values(field: CommandField, value: JsonValue) -> tuple[JsonValue, ...]:
    if field.multiple:
        if not isinstance(value, list) or not value:
            raise InvalidInputError(f"{field.label} must contain at least one value")
        return tuple(value)
    if isinstance(value, list | dict):
        raise InvalidInputError(f"{field.label} must contain one value")
    return (value,)


def _scalar_value(field: CommandField, value: JsonValue) -> str:
    if value is None or isinstance(value, list | dict | bool):
        raise InvalidInputError(f"{field.label} has an invalid value")
    if field.value_kind is CommandValueKind.INTEGER:
        number = _integer_value(field, value)
        _check_bounds(field, number)
        return str(number)
    if field.value_kind is CommandValueKind.FLOAT:
        number = _float_value(field, value)
        _check_bounds(field, number)
        return format(number, "g")
    if not isinstance(value, str):
        raise InvalidInputError(f"{field.label} must be text")
    if field.value_kind is CommandValueKind.CHOICE and value not in field.choices:
        choices = ", ".join(field.choices)
        raise InvalidInputError(f"{field.label} must be one of: {choices}")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise InvalidInputError(f"{field.label} contains blocked characters")
    if not value:
        raise InvalidInputError(f"{field.label} cannot be empty")
    if field.name == "base_url":
        _reject_url_credentials(field, value)
    return value


def _integer_value(field: CommandField, value: str | int | float) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and INTEGER_PATTERN.fullmatch(value):
        return int(value)
    raise InvalidInputError(f"{field.label} must be a whole number")


def _float_value(field: CommandField, value: str | int | float) -> float:
    try:
        number = float(value)
    except (OverflowError, ValueError) as error:
        raise InvalidInputError(f"{field.label} must be a number") from error
    if not math.isfinite(number):
        raise InvalidInputError(f"{field.label} must be finite")
    return number


def _check_bounds(field: CommandField, value: int | float) -> None:
    if field.minimum is not None and value < field.minimum:
        raise InvalidInputError(f"{field.label} must be at least {field.minimum}")
    if field.maximum is not None and value > field.maximum:
        raise InvalidInputError(f"{field.label} must be at most {field.maximum}")


def _missing(value: JsonValue) -> bool:
    return value is None or value == ""


def _safe_positional_path(value: str) -> str:
    return f"./{value}" if value.startswith("-") else value


def _reject_url_credentials(field: CommandField, value: str) -> None:
    parsed = urlsplit(value)
    if parsed.username is not None or parsed.password is not None:
        raise InvalidInputError(f"{field.label} cannot contain a username or password")
