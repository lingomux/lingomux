from typing import cast

from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.studio import (
    CommandFieldKind,
    CommandValueKind,
    StudioRiskKind,
    build_command_catalog,
)


def cli_group() -> TyperGroup:
    return cast(TyperGroup, get_command(app))


def test_catalog_describes_all_visible_cli_commands() -> None:
    catalog = build_command_catalog(cli_group())

    names = {command.name for command in catalog}
    assert "transcribe-fast" in names
    assert "burn" in names
    assert "auto-burn" in names
    assert "acquire-batch" in names
    assert "review" in names


def test_catalog_describes_burn_paths_and_bounds() -> None:
    catalog = build_command_catalog(cli_group())
    burn = next(command for command in catalog if command.name == "burn")
    fields = {field.name: field for field in burn.fields}

    assert fields["media"].field_kind is CommandFieldKind.ARGUMENT
    assert fields["media"].value_kind is CommandValueKind.PATH
    assert fields["media"].path_exists is True
    assert fields["font_size"].minimum == 8
    assert fields["font_size"].maximum == 200
    assert fields["font_size"].option == "--font-size"
    assert fields["font_size"].aliases == ("-s",)


def test_catalog_records_boolean_pairs() -> None:
    catalog = build_command_catalog(cli_group())
    review = next(command for command in catalog if command.name == "review")
    open_browser = next(field for field in review.fields if field.name == "open_browser")

    assert open_browser.value_kind is CommandValueKind.BOOLEAN
    assert open_browser.default is True
    assert open_browser.option == "--open"
    assert open_browser.negative_option == "--no-open"


def test_catalog_records_literal_choices() -> None:
    catalog = build_command_catalog(cli_group())
    translate = next(command for command in catalog if command.name == "translate")
    provider = next(field for field in translate.fields if field.name == "provider_name")

    assert provider.value_kind is CommandValueKind.CHOICE
    assert provider.choices == ("argos", "ollama")


def test_catalog_can_hide_recursive_ui_commands() -> None:
    catalog = build_command_catalog(cli_group(), excluded=frozenset({"review"}))

    assert "review" not in {command.name for command in catalog}


def test_catalog_marks_network_and_model_download_risks() -> None:
    catalog = build_command_catalog(cli_group())
    speech = next(command for command in catalog if command.name == "speech")

    risks = {risk.kind: risk for risk in speech.risks}
    assert risks[StudioRiskKind.NETWORK_ACCESS].trigger_field == "allow_network"
    assert risks[StudioRiskKind.MODEL_DOWNLOAD].trigger_field == "allow_model_download"
    assert risks[StudioRiskKind.OVERWRITE].trigger_field == "overwrite"


def test_catalog_marks_review_edit_and_browser_risks() -> None:
    catalog = build_command_catalog(cli_group())
    review = next(command for command in catalog if command.name == "review")

    assert {risk.kind for risk in review.risks} == {
        StudioRiskKind.BROWSER_LAUNCH,
        StudioRiskKind.IN_PLACE_EDIT,
    }


def test_catalog_describes_required_local_tools() -> None:
    catalog = build_command_catalog(cli_group())
    faster = next(command for command in catalog if command.name == "transcribe-fast")
    provider = next(command for command in catalog if command.name == "search-subtitles")

    assert faster.capabilities == ("ffmpeg", "ffprobe", "faster-whisper")
    assert provider.capabilities == ("opensubtitles-key",)


def test_catalog_describes_supported_path_suffixes() -> None:
    commands = {item.name: item for item in build_command_catalog(cli_group())}
    burn_fields = {field.name: field for field in commands["burn"].fields}
    automatic_fields = {field.name: field for field in commands["auto-burn"].fields}
    run_fields = {field.name: field for field in commands["run"].fields}
    batch_fields = {field.name: field for field in commands["acquire-batch"].fields}

    assert burn_fields["subtitle"].suffixes == (".ass", ".srt", ".ssa", ".vtt")
    assert burn_fields["output"].suffixes == (".m4v", ".mkv", ".mov", ".mp4")
    assert automatic_fields["subtitle"].suffixes == (".ass", ".srt", ".ssa", ".vtt")
    assert automatic_fields["output"].suffixes == (".m4v", ".mkv", ".mov", ".mp4")
    assert commands["auto-burn"].capabilities == ("ffmpeg", "ffprobe")
    assert run_fields["manifest_output"].suffixes == (".json",)
    assert batch_fields["state"].suffixes == (".json",)
    assert commands["acquire-batch"].capabilities == (
        "ffmpeg",
        "ffprobe",
        "opensubtitles-key",
    )
    assert burn_fields["media"].suffixes == ()
