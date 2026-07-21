from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.studio.workspace import StudioWorkspace, WorkspaceEntryKind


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
