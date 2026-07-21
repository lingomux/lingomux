from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import InvalidInputError

MAXIMUM_DIRECTORY_ENTRIES = 2_000


class WorkspaceEntryKind(StrEnum):
    DIRECTORY = "directory"
    FILE = "file"


class WorkspaceEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=1_024)
    path: str = Field(min_length=1, max_length=32_768)
    kind: WorkspaceEntryKind
    size_bytes: int | None = Field(default=None, ge=0)
    suffix: str = Field(default="", max_length=100)


class WorkspaceListing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    root: Path
    path: str
    parent: str | None = None
    entries: tuple[WorkspaceEntry, ...]
    truncated: bool = False


class StudioWorkspace:
    def __init__(self, root: Path) -> None:
        resolved = root.resolve()
        if not resolved.is_dir():
            raise InvalidInputError(f"Studio workspace does not exist: {resolved}")
        self._root = resolved

    @property
    def root(self) -> Path:
        return self._root

    def resolve(self, value: str | Path) -> Path:
        supplied = Path(value)
        candidate = (
            supplied.resolve() if supplied.is_absolute() else (self._root / supplied).resolve()
        )
        try:
            candidate.relative_to(self._root)
        except ValueError as error:
            raise InvalidInputError("Path is outside the studio workspace") from error
        return candidate

    def listing(self, relative: str = ".") -> WorkspaceListing:
        directory = self.resolve(relative or ".")
        if not directory.is_dir():
            raise InvalidInputError(f"Workspace path is not a directory: {relative}")
        entries = self._entries(directory)
        selected = entries[:MAXIMUM_DIRECTORY_ENTRIES]
        current = self._relative(directory)
        parent_path = directory.parent if directory != self._root else None
        return WorkspaceListing(
            root=self._root,
            path=current,
            parent=self._relative(parent_path) if parent_path is not None else None,
            entries=tuple(selected),
            truncated=len(entries) > len(selected),
        )

    def _entries(self, directory: Path) -> list[WorkspaceEntry]:
        entries: list[WorkspaceEntry] = []
        try:
            children = list(directory.iterdir())
        except OSError as error:
            relative = self._relative(directory)
            raise InvalidInputError(f"Cannot list workspace path: {relative}") from error
        for child in children:
            try:
                resolved = child.resolve()
                resolved.relative_to(self._root)
                if resolved.is_dir():
                    kind = WorkspaceEntryKind.DIRECTORY
                    size = None
                elif resolved.is_file():
                    kind = WorkspaceEntryKind.FILE
                    size = resolved.stat().st_size
                else:
                    continue
            except (OSError, ValueError):
                continue
            entries.append(
                WorkspaceEntry(
                    name=child.name,
                    path=self._relative(resolved),
                    kind=kind,
                    size_bytes=size,
                    suffix=child.suffix.casefold(),
                )
            )
        entries.sort(key=lambda item: (item.kind is WorkspaceEntryKind.FILE, item.name.casefold()))
        return entries

    def _relative(self, path: Path) -> str:
        relative = path.relative_to(self._root)
        return "." if not relative.parts else str(relative)
