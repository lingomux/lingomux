from __future__ import annotations

from collections.abc import Sequence

from lingomux.errors import InvalidInputError
from lingomux.studio.models import CommandDefinition, CommandRequest, CommandRisk


def active_command_risks(
    catalog: Sequence[CommandDefinition],
    request: CommandRequest,
) -> tuple[CommandRisk, ...]:
    definition = next((item for item in catalog if item.name == request.command), None)
    if definition is None:
        raise InvalidInputError(f"Unknown studio command: {request.command}")
    fields = {field.name: field for field in definition.fields}
    active: list[CommandRisk] = []
    for risk in definition.risks:
        if risk.trigger_field is None:
            active.append(risk)
            continue
        field = fields.get(risk.trigger_field)
        if field is None:
            raise InvalidInputError(
                f"Studio risk trigger is not defined: {risk.trigger_field}"
            )
        value = request.values.get(field.name, field.default)
        if value == risk.trigger_value:
            active.append(risk)
    return tuple(active)
