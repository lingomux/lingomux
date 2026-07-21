from typing import cast

from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.studio import CommandRequest, ShellKind, build_command_catalog, preview_command


def test_preview_keeps_execution_arguments_and_copy_text() -> None:
    group = cast(TyperGroup, get_command(app))
    catalog = build_command_catalog(group)
    request = CommandRequest(
        command="inspect",
        values={"media": "film name.mkv"},
        shell=ShellKind.POWERSHELL,
    )

    preview = preview_command(catalog, request)

    assert preview.arguments == ("inspect", "film name.mkv")
    assert preview.rendered == "& lingomux inspect 'film name.mkv'"
