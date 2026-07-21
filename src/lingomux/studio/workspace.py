from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from itertools import islice
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag
from lingomux.studio.models import CommandDefinition, CommandField, CommandRequest, CommandValueKind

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

    def relative(self, path: Path) -> str:
        resolved = self.resolve(path)
        return self._relative(resolved)

    def listing(self, relative: str = ".") -> WorkspaceListing:
        directory = self.resolve(relative or ".")
        if not directory.is_dir():
            raise InvalidInputError(f"Workspace path is not a directory: {relative}")
        entries, truncated = self._entries(directory)
        current = self._relative(directory)
        parent_path = directory.parent if directory != self._root else None
        return WorkspaceListing(
            root=self._root,
            path=current,
            parent=self._relative(parent_path) if parent_path is not None else None,
            entries=tuple(entries),
            truncated=truncated,
        )

    def _entries(self, directory: Path) -> tuple[list[WorkspaceEntry], bool]:
        entries: list[WorkspaceEntry] = []
        try:
            children = list(islice(directory.iterdir(), MAXIMUM_DIRECTORY_ENTRIES + 1))
        except OSError as error:
            relative = self._relative(directory)
            raise InvalidInputError(f"Cannot list workspace path: {relative}") from error
        truncated = len(children) > MAXIMUM_DIRECTORY_ENTRIES
        for child in children[:MAXIMUM_DIRECTORY_ENTRIES]:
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
        return entries, truncated

    def _relative(self, path: Path) -> str:
        relative = path.relative_to(self._root)
        return "." if not relative.parts else str(relative)


def validate_workspace_request(
    catalog: Sequence[CommandDefinition],
    request: CommandRequest,
    workspace: StudioWorkspace,
) -> CommandRequest:
    definition = next((item for item in catalog if item.name == request.command), None)
    if definition is None:
        raise InvalidInputError(f"Unknown studio command: {request.command}")
    fields = {field.name: field for field in definition.fields}
    normalized = dict(request.values)
    for name, value in request.values.items():
        field = fields.get(name)
        if field is None or value is None:
            continue
        if name in {"language", "source_language", "target_language"}:
            if not isinstance(value, str):
                raise InvalidInputError(f"{field.label} must be a language tag")
            normalized[name] = normalize_language_tag(value)
            continue
        if field.value_kind is not CommandValueKind.PATH:
            continue
        if field.multiple:
            if not isinstance(value, list):
                raise InvalidInputError(f"{field.label} must contain path values")
            normalized[name] = [_validated_path(field, item, workspace) for item in value]
        else:
            normalized[name] = _validated_path(field, value, workspace)
    if normalized.get("source_language") and normalized.get("source_language") == normalized.get(
        "target_language"
    ):
        raise InvalidInputError("Source and target languages must be different")
    return CommandRequest(command=request.command, values=normalized, shell=request.shell)


def _validated_path(
    field: CommandField,
    value: JsonValue,
    workspace: StudioWorkspace,
) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidInputError(f"{field.label} must be a workspace path")
    resolved = workspace.resolve(value)
    suffix = resolved.suffix.casefold()
    if field.suffixes and suffix not in field.suffixes:
        accepted = ", ".join(field.suffixes)
        raise InvalidInputError(f"{field.label} must use one of these file types: {accepted}")
    if field.path_exists and not resolved.exists():
        raise InvalidInputError(f"{field.label} does not exist in the workspace")
    if resolved.exists():
        if resolved.is_file() and not field.file_okay:
            raise InvalidInputError(f"{field.label} must be a directory")
        if resolved.is_dir() and not field.directory_okay:
            raise InvalidInputError(f"{field.label} must be a file")
    elif not resolved.parent.is_dir():
        raise InvalidInputError(f"{field.label} parent directory does not exist")
    return workspace.relative(resolved)
