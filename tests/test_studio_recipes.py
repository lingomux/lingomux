from typing import cast

from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.studio import StudioRiskKind, build_command_catalog
from lingomux.studio.recipes import RECIPES, build_recipe_catalog


def test_recipe_catalog_matches_real_commands() -> None:
    commands = build_command_catalog(cast(TyperGroup, get_command(app)))

    recipes = build_recipe_catalog(commands)

    assert recipes == RECIPES
    assert len({recipe.recipe_id for recipe in recipes}) == len(recipes)
    assert {recipe.command for recipe in recipes} <= {command.name for command in commands}


def test_recipe_catalog_marks_external_actions() -> None:
    automatic = next(recipe for recipe in RECIPES if recipe.recipe_id == "automatic-hard-subtitle")
    provider = next(recipe for recipe in RECIPES if recipe.recipe_id == "provider-fetch")
    faster = next(recipe for recipe in RECIPES if recipe.recipe_id == "fast-transcript")

    assert provider.network_access is True
    assert automatic.network_access is True
    assert automatic.capabilities == ("ffmpeg", "ffprobe")
    assert provider.capabilities == ("opensubtitles-key",)
    assert faster.network_access is False
    assert "faster-whisper" in faster.capabilities


def test_recipe_catalog_omits_unavailable_commands() -> None:
    commands = build_command_catalog(cast(TyperGroup, get_command(app)))
    limited = tuple(command for command in commands if command.name == "inspect")

    recipes = build_recipe_catalog(limited)

    assert [recipe.recipe_id for recipe in recipes] == ["inspect-media"]


def test_recipe_network_flags_match_command_risks() -> None:
    commands = build_command_catalog(cast(TyperGroup, get_command(app)))
    network_commands = {
        command.name
        for command in commands
        if any(risk.kind is StudioRiskKind.NETWORK_ACCESS for risk in command.risks)
    }

    for recipe in RECIPES:
        assert recipe.network_access is (recipe.command in network_commands)
