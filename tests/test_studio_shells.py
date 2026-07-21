import pytest

from lingomux.errors import InvalidInputError
from lingomux.studio import ShellKind, render_shell_command


def test_renders_powershell_paths_and_quotes() -> None:
    rendered = render_shell_command(
        ("inspect", "C:\\Films\\Director's Cut.mkv"),
        shell=ShellKind.POWERSHELL,
    )

    assert rendered == "lingomux inspect 'C:\\Films\\Director''s Cut.mkv'"


def test_renders_posix_arguments() -> None:
    rendered = render_shell_command(
        ("translate", "film.srt", "--register", "natural dialogue"),
        shell=ShellKind.POSIX,
    )

    assert rendered == "lingomux translate film.srt --register 'natural dialogue'"


def test_renders_cmd_expansion_characters() -> None:
    rendered = render_shell_command(
        ("inspect", r"C:\Films\100% ready!\film.mkv"),
        shell=ShellKind.CMD,
    )

    assert rendered == ('"lingomux" "inspect" "C:\\Films\\100"^%" ready"^!"\\film.mkv"')


def test_renders_cmd_embedded_quotes_and_slashes() -> None:
    rendered = render_shell_command(
        ("inspect", 'C:\\Films\\a "quote"\\'),
        shell=ShellKind.CMD,
    )

    assert rendered == '"lingomux" "inspect" "C:\\Films\\a \\"quote\\"\\\\"'


@pytest.mark.parametrize("blocked", ["line\nbreak", "return\rbreak", "null\x00byte"])
def test_rejects_blocked_shell_characters(blocked: str) -> None:
    with pytest.raises(InvalidInputError, match="blocked characters"):
        render_shell_command(("inspect", blocked), shell=ShellKind.POWERSHELL)
