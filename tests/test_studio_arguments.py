from pathlib import Path
from typing import cast

import pytest
from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.studio import CommandRequest, build_command_catalog
from lingomux.studio.arguments import build_command_arguments


def catalog():
    group = cast(TyperGroup, get_command(app))
    return build_command_catalog(group, excluded=frozenset({"ui"}))


def test_builds_required_arguments_and_options(tmp_path: Path) -> None:
    media = tmp_path / "film name.mkv"
    request = CommandRequest(
        command="transcribe-fast",
        values={"media": str(media), "output": "result.srt", "language": "fa"},
    )

    assert build_command_arguments(catalog(), request) == (
        "transcribe-fast",
        str(media),
        "--output",
        "result.srt",
        "--language",
        "fa",
    )


def test_omits_values_that_match_defaults() -> None:
    request = CommandRequest(
        command="transcribe-fast",
        values={
            "media": "film.mkv",
            "output": "film.fa.srt",
            "model": "large-v3",
            "beam_size": 5,
        },
    )

    assert build_command_arguments(catalog(), request) == (
        "transcribe-fast",
        "film.mkv",
        "--output",
        "film.fa.srt",
    )


def test_renders_negative_boolean_flags() -> None:
    request = CommandRequest(
        command="transcribe-fast",
        values={
            "media": "film.mkv",
            "output": "film.srt",
            "vad_filter": False,
        },
    )

    assert build_command_arguments(catalog(), request)[-1] == "--no-vad-filter"


def test_rejects_unknown_command_fields() -> None:
    request = CommandRequest(command="inspect", values={"media": "film.mkv", "raw": True})

    with pytest.raises(InvalidInputError, match="Unknown fields"):
        build_command_arguments(catalog(), request)


def test_rejects_missing_required_values() -> None:
    request = CommandRequest(command="burn", values={"media": "film.mkv"})

    with pytest.raises(InvalidInputError, match="Subtitle is required"):
        build_command_arguments(catalog(), request)


def test_checks_numeric_ranges() -> None:
    request = CommandRequest(
        command="burn",
        values={
            "media": "film.mkv",
            "subtitle": "film.srt",
            "output": "burned.mkv",
            "font_size": 500,
        },
    )

    with pytest.raises(InvalidInputError, match="Font size must be at most 200"):
        build_command_arguments(catalog(), request)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_rejects_nonfinite_numbers(value: str) -> None:
    request = CommandRequest(
        command="burn",
        values={
            "media": "film.mkv",
            "subtitle": "film.srt",
            "output": "burned.mkv",
            "font_size": value,
        },
    )

    with pytest.raises(InvalidInputError, match="Font size must be finite"):
        build_command_arguments(catalog(), request)


def test_rejects_float_overflow() -> None:
    request = CommandRequest(
        command="burn",
        values={
            "media": "film.mkv",
            "subtitle": "film.srt",
            "output": "burned.mkv",
            "font_size": 10**400,
        },
    )

    with pytest.raises(InvalidInputError, match="Font size must be a number"):
        build_command_arguments(catalog(), request)


def test_rejects_multiline_arguments() -> None:
    request = CommandRequest(command="inspect", values={"media": "film.mkv\nwhoami"})

    with pytest.raises(InvalidInputError, match="blocked characters"):
        build_command_arguments(catalog(), request)


@pytest.mark.parametrize("filename", ["--help", "-film.mkv"])
def test_protects_option_like_positional_paths(filename: str) -> None:
    request = CommandRequest(command="inspect", values={"media": filename})

    assert build_command_arguments(catalog(), request) == ("inspect", f"./{filename}")


def test_rejects_credentials_in_service_urls() -> None:
    request = CommandRequest(
        command="translate",
        values={
            "subtitle": "film.srt",
            "output": "film.fa.srt",
            "source_language": "en",
            "target_language": "fa",
            "model": "test",
            "base_url": "http://user:placeholder@localhost:11434",
        },
    )

    with pytest.raises(InvalidInputError, match="cannot contain a username or password"):
        build_command_arguments(catalog(), request)
