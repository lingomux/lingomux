from __future__ import annotations

from collections.abc import Sequence

from lingomux.studio.arguments import build_command_arguments
from lingomux.studio.models import CommandDefinition, CommandPreview, CommandRequest
from lingomux.studio.shells import render_shell_command


def preview_command(
    catalog: Sequence[CommandDefinition],
    request: CommandRequest,
) -> CommandPreview:
    arguments = build_command_arguments(catalog, request)
    return CommandPreview(
        command=request.command,
        arguments=arguments,
        shell=request.shell,
        rendered=render_shell_command(arguments, shell=request.shell),
    )
