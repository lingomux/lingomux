from pathlib import Path
from typing import cast

import pytest
from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.studio import CommandRequest, build_command_catalog
from lingomux.studio.workspace import (
    MAXIMUM_DIRECTORY_ENTRIES,
    StudioWorkspace,
    WorkspaceEntryKind,
    validate_workspace_request,
)


def catalog():
    return build_command_catalog(cast(TyperGroup, get_command(app)))


def test_workspace_lists_directories_before_files(tmp_path: Path) -> None:
    (tmp_path / "Series").mkdir()
    (tmp_path / "z.mkv").write_bytes(b"video")
    (tmp_path / "a.srt").write_text("subtitle", encoding="utf-8")
    workspace = StudioWorkspace(tmp_path)

    listing = workspace.listing()

    assert [item.name for item in listing.entries] == ["Series", "a.srt", "z.mkv"]
    assert listing.entries[0].kind is WorkspaceEntryKind.DIRECTORY
    assert listing.entries[1].size_bytes == 8
    assert listing.parent is None


def test_workspace_lists_nested_parent(tmp_path: Path) -> None:
    nested = tmp_path / "Series" / "Season 1"
    nested.mkdir(parents=True)
    workspace = StudioWorkspace(tmp_path)

    listing = workspace.listing("Series/Season 1")

    assert listing.path == str(Path("Series") / "Season 1")
    assert listing.parent == "Series"


def test_workspace_lists_unicode_names_and_normalizes_suffixes(tmp_path: Path) -> None:
    (tmp_path / "قسمت ۰۱.mkv").write_bytes(b"video")
    (tmp_path / "قسمت ۰۱.FA.SRT").write_text("subtitle", encoding="utf-8")
    workspace = StudioWorkspace(tmp_path)

    listing = workspace.listing()
    entries = {item.name: item for item in listing.entries}

    assert set(entries) == {"قسمت ۰۱.mkv", "قسمت ۰۱.FA.SRT"}
    assert entries["قسمت ۰۱.FA.SRT"].suffix == ".srt"
    assert workspace.resolve(entries["قسمت ۰۱.mkv"].path).read_bytes() == b"video"


def test_workspace_rejects_parent_escape(tmp_path: Path) -> None:
    workspace = StudioWorkspace(tmp_path)

    with pytest.raises(InvalidInputError, match="outside"):
        workspace.resolve("../private.mkv")


def test_workspace_rejects_missing_root(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="does not exist"):
        StudioWorkspace(tmp_path / "missing")


def test_workspace_rejects_file_listing(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    workspace = StudioWorkspace(tmp_path)

    with pytest.raises(InvalidInputError, match="not a directory"):
        workspace.listing("film.mkv")


def test_request_paths_stay_relative_to_workspace(tmp_path: Path) -> None:
    media = tmp_path / "Films" / "film.mkv"
    media.parent.mkdir()
    media.write_bytes(b"video")
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(command="inspect", values={"media": str(media)})

    validated = validate_workspace_request(catalog(), request, workspace)

    assert validated.values["media"] == str(Path("Films") / "film.mkv")


def test_request_rejects_missing_input(tmp_path: Path) -> None:
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(command="inspect", values={"media": "missing.mkv"})

    with pytest.raises(InvalidInputError, match="does not exist"):
        validate_workspace_request(catalog(), request, workspace)


def test_request_accepts_output_in_existing_directory(tmp_path: Path) -> None:
    media = tmp_path / "film.mkv"
    subtitle = tmp_path / "film.srt"
    media.write_bytes(b"video")
    subtitle.write_text("subtitle", encoding="utf-8")
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(
        command="burn",
        values={"media": "film.mkv", "subtitle": "film.srt", "output": "burned.mkv"},
    )

    validated = validate_workspace_request(catalog(), request, workspace)

    assert validated.values["output"] == "burned.mkv"


def test_request_rejects_an_unsupported_file_suffix(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    (tmp_path / "film.txt").write_text("subtitle", encoding="utf-8")
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(
        command="burn",
        values={"media": "film.mkv", "subtitle": "film.txt", "output": "burned.mkv"},
    )

    with pytest.raises(InvalidInputError, match=r"Subtitle.*\.ass, \.srt, \.ssa, \.vtt"):
        validate_workspace_request(catalog(), request, workspace)


def test_request_accepts_file_suffix_without_case_sensitivity(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    (tmp_path / "film.SRT").write_text("subtitle", encoding="utf-8")
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(
        command="burn",
        values={"media": "film.mkv", "subtitle": "film.SRT", "output": "burned.MKV"},
    )

    validated = validate_workspace_request(catalog(), request, workspace)

    assert validated.values["subtitle"] == "film.SRT"


def test_request_rejects_directory_for_media_file(tmp_path: Path) -> None:
    (tmp_path / "Films").mkdir()
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(command="inspect", values={"media": "Films"})

    with pytest.raises(InvalidInputError, match="must be a file"):
        validate_workspace_request(catalog(), request, workspace)


def test_request_normalizes_language_tags(tmp_path: Path) -> None:
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(
        command="translate",
        values={
            "subtitle": "source.srt",
            "output": "target.srt",
            "source_language": "EN-us",
            "target_language": "FA",
        },
    )
    (tmp_path / "source.srt").touch()

    validated = validate_workspace_request(catalog(), request, workspace)

    assert validated.values["source_language"] == "en-US"
    assert validated.values["target_language"] == "fa"


def test_request_rejects_equal_translation_languages(tmp_path: Path) -> None:
    workspace = StudioWorkspace(tmp_path)
    request = CommandRequest(
        command="translate",
        values={
            "subtitle": "source.srt",
            "output": "target.srt",
            "source_language": "fa",
            "target_language": "FA",
        },
    )
    (tmp_path / "source.srt").touch()

    with pytest.raises(InvalidInputError, match="must be different"):
        validate_workspace_request(catalog(), request, workspace)


def test_workspace_bounds_large_directory_listings(tmp_path: Path) -> None:
    for index in range(MAXIMUM_DIRECTORY_ENTRIES + 1):
        (tmp_path / f"subtitle-{index:04}.srt").touch()
    workspace = StudioWorkspace(tmp_path)

    listing = workspace.listing()

    assert len(listing.entries) == MAXIMUM_DIRECTORY_ENTRIES
    assert listing.truncated is True
