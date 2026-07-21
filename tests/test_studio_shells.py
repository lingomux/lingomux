import os
import subprocess
import sys
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.studio import ShellKind, render_shell_command


def test_renders_powershell_paths_and_quotes() -> None:
    rendered = render_shell_command(
        ("inspect", "C:\\Films\\Director's Cut.mkv"),
        shell=ShellKind.POWERSHELL,
    )

    assert rendered == "& lingomux inspect 'C:\\Films\\Director''s Cut.mkv'"


def test_powershell_calls_quoted_executable_paths() -> None:
    rendered = render_shell_command(
        ("doctor",),
        shell=ShellKind.POWERSHELL,
        executable=r"C:\Program Files\LingoMux\lingomux.exe",
    )

    assert rendered == "& 'C:\\Program Files\\LingoMux\\lingomux.exe' doctor"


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

    assert rendered == '"lingomux" "inspect" "C:\\Films\\a ""quote""\\\\"'


@pytest.mark.parametrize("blocked", ["line\nbreak", "return\rbreak", "null\x00byte"])
def test_rejects_blocked_shell_characters(blocked: str) -> None:
    with pytest.raises(InvalidInputError, match="blocked characters"):
        render_shell_command(("inspect", blocked), shell=ShellKind.POWERSHELL)


@pytest.mark.skipif(os.name != "nt", reason="requires cmd.exe")
def test_cmd_rendering_round_trips_expansion_characters() -> None:
    value = '100%PATH% !PATH! & "quoted" \\'
    rendered = render_shell_command(
        ("-c", "import sys; print(sys.argv[1])", value),
        shell=ShellKind.CMD,
        executable=sys.executable,
    )

    result = subprocess.run(
        ("cmd.exe", "/d", "/v:on", "/q"),
        check=True,
        capture_output=True,
        input=f"{rendered}\nexit\n",
        text=True,
        encoding="utf-8",
    )

    assert any(line.endswith(value) for line in result.stdout.splitlines())


@pytest.mark.skipif(os.name != "nt", reason="requires Windows PowerShell")
def test_powershell_rendering_round_trips_metacharacters() -> None:
    value = "100% $env:PATH ` tick ' quote"
    rendered = render_shell_command(
        ("-c", "import sys; print(sys.argv[1])", value),
        shell=ShellKind.POWERSHELL,
        executable=sys.executable,
    )

    result = subprocess.run(
        ("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", rendered),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.stdout.strip() == value


@pytest.mark.skipif(os.name != "nt", reason="requires Windows PowerShell")
def test_powershell_runs_executable_path_with_spaces(tmp_path: Path) -> None:
    script_dir = tmp_path / "Program Files" / "LingoMux"
    script_dir.mkdir(parents=True)
    script = script_dir / "lingomux.cmd"
    script.write_text("@echo off\r\necho %~1\r\n", encoding="utf-8")
    rendered = render_shell_command(
        ("doctor",),
        shell=ShellKind.POWERSHELL,
        executable=str(script),
    )

    result = subprocess.run(
        ("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", rendered),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.stdout.strip() == "doctor"
