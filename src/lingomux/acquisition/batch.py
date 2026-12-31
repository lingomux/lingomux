from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

from lingomux.acquisition.identity import media_identity_from_path
from lingomux.acquisition.models import MediaIdentity
from lingomux.acquisition.provider import NormalizedLanguage
from lingomux.errors import InvalidInputError, LingoMuxError
from lingomux.languages import normalize_language_tag
from lingomux.subtitles import read_subtitle

SUPPORTED_BATCH_MEDIA_SUFFIXES = frozenset(
    {
        ".3gp",
        ".3g2",
        ".asf",
        ".avi",
        ".divx",
        ".dv",
        ".f4v",
        ".flv",
        ".m2ts",
        ".m2v",
        ".m4v",
        ".mkv",
        ".mod",
        ".mov",
        ".mp4",
        ".mpeg",
        ".mpg",
        ".mts",
        ".mxf",
        ".ogv",
        ".qt",
        ".rm",
        ".rmvb",
        ".ts",
        ".tod",
        ".vob",
        ".webm",
        ".wmv",
        ".wtv",
    }
)
SUPPORTED_BATCH_SUBTITLE_SUFFIXES = (".srt", ".vtt", ".ass", ".ssa")

SequenceItem = TypeVar("SequenceItem")


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


ImmutablePaths = Annotated[Sequence[str], AfterValidator(_freeze_sequence)]
ImmutableBatchItems = Annotated[Sequence["BatchAcquisitionItem"], AfterValidator(_freeze_sequence)]


class BatchAcquisitionItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    media_path: str = Field(min_length=1)
    output_directory: str = Field(min_length=1)
    identity: MediaIdentity
    status: Literal["ready", "accepted", "ambiguous"]
    accepted_outputs: ImmutablePaths = Field(default_factory=tuple, validate_default=True)
    reason: str | None = Field(default=None, min_length=1, max_length=1_000)

    @model_validator(mode="after")
    def validate_status_details(self) -> BatchAcquisitionItem:
        if self.status == "accepted" and not self.accepted_outputs:
            raise ValueError("accepted batch item must name an existing subtitle")
        if self.status != "accepted" and self.accepted_outputs:
            raise ValueError("only accepted batch items can name existing subtitles")
        if self.status == "ready" and self.reason is not None:
            raise ValueError("ready batch item cannot have a blocking reason")
        if self.status != "ready" and self.reason is None:
            raise ValueError("non-ready batch item must explain why it is not ready")
        return self

    @field_serializer("accepted_outputs")
    def serialize_paths(self, value: Sequence[str]) -> list[str]:
        return list(value)


class BatchAcquisitionPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    directory: str = Field(min_length=1)
    output_directory: str | None = Field(default=None, min_length=1)
    language: NormalizedLanguage
    recursive: bool
    items: ImmutableBatchItems = Field(default_factory=tuple, validate_default=True)

    @property
    def ready_count(self) -> int:
        return sum(item.status == "ready" for item in self.items)

    @property
    def accepted_count(self) -> int:
        return sum(item.status == "accepted" for item in self.items)

    @property
    def ambiguous_count(self) -> int:
        return sum(item.status == "ambiguous" for item in self.items)

    @field_serializer("items")
    def serialize_items(self, value: Sequence[BatchAcquisitionItem]) -> list[BatchAcquisitionItem]:
        return list(value)


def plan_directory_acquisition(
    directory: Path,
    *,
    language: str,
    output_directory: Path | None = None,
    recursive: bool = True,
    maximum_media_files: int = 10_000,
) -> BatchAcquisitionPlan:
    if maximum_media_files < 1:
        raise ValueError("maximum media files must be greater than zero")
    root = directory.resolve()
    if not root.is_dir():
        raise InvalidInputError(f"Batch acquisition directory does not exist: {root}")
    output_root = output_directory.resolve() if output_directory is not None else None
    if output_root is not None and output_root.exists() and not output_root.is_dir():
        raise InvalidInputError(f"Batch output path is not a directory: {output_root}")
    normalized_language = normalize_language_tag(language)

    media_paths = _discover_media_paths(
        root,
        recursive=recursive,
        output_root=output_root,
        maximum_media_files=maximum_media_files,
    )
    items = [
        _plan_media_item(
            root,
            media_path,
            language=normalized_language,
            output_root=output_root,
        )
        for media_path in media_paths
    ]
    items = _mark_duplicate_identities(items)
    return BatchAcquisitionPlan(
        directory=str(root),
        output_directory=str(output_root) if output_root is not None else None,
        language=normalized_language,
        recursive=recursive,
        items=items,
    )


def _discover_media_paths(
    root: Path,
    *,
    recursive: bool,
    output_root: Path | None,
    maximum_media_files: int,
) -> tuple[Path, ...]:
    try:
        candidates = root.rglob("*") if recursive else root.iterdir()
        media_paths: list[Path] = []
        for path in candidates:
            if not path.is_file() or path.suffix.casefold() not in SUPPORTED_BATCH_MEDIA_SUFFIXES:
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(root) or _is_separate_output_path(
                resolved,
                root=root,
                output_root=output_root,
            ):
                continue
            media_paths.append(resolved)
            if len(media_paths) > maximum_media_files:
                raise InvalidInputError(
                    f"Batch acquisition found more than {maximum_media_files} media files"
                )
    except OSError as error:
        raise InvalidInputError(f"Cannot scan batch acquisition directory: {root}") from error
    return tuple(sorted(media_paths, key=lambda path: path.relative_to(root).as_posix().casefold()))


def _is_separate_output_path(path: Path, *, root: Path, output_root: Path | None) -> bool:
    return output_root is not None and output_root != root and path.is_relative_to(output_root)


def _plan_media_item(
    root: Path,
    media_path: Path,
    *,
    language: str,
    output_root: Path | None,
) -> BatchAcquisitionItem:
    relative_path = media_path.relative_to(root)
    target_directory = (
        media_path.parent if output_root is None else output_root.joinpath(relative_path.parent)
    )
    identity = media_identity_from_path(media_path)
    accepted_outputs, rejected_outputs = _inspect_existing_outputs(
        target_directory,
        media_path.stem,
        language=language,
    )
    if rejected_outputs:
        names = ", ".join(path.name for path in rejected_outputs)
        return BatchAcquisitionItem(
            media_path=str(media_path),
            output_directory=str(target_directory),
            identity=identity,
            status="ambiguous",
            reason=f"Existing subtitle could not be validated: {names}",
        )
    if accepted_outputs:
        return BatchAcquisitionItem(
            media_path=str(media_path),
            output_directory=str(target_directory),
            identity=identity,
            status="accepted",
            accepted_outputs=[str(path) for path in accepted_outputs],
            reason="A validated subtitle already exists",
        )
    return BatchAcquisitionItem(
        media_path=str(media_path),
        output_directory=str(target_directory),
        identity=identity,
        status="ready",
    )


def _inspect_existing_outputs(
    directory: Path,
    media_stem: str,
    *,
    language: str,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    if not directory.is_dir():
        return (), ()
    expected_stem = f"{media_stem}.{language}".casefold()
    accepted: list[Path] = []
    rejected: list[Path] = []
    try:
        candidates = tuple(directory.iterdir())
    except OSError as error:
        raise InvalidInputError(f"Cannot inspect batch output directory: {directory}") from error
    for path in candidates:
        if (
            not path.is_file()
            or path.suffix.casefold() not in SUPPORTED_BATCH_SUBTITLE_SUFFIXES
            or path.stem.casefold() != expected_stem
        ):
            continue
        try:
            document = read_subtitle(path, language=language)
        except (LingoMuxError, OSError):
            rejected.append(path.resolve())
            continue
        if document.cues:
            accepted.append(path.resolve())
        else:
            rejected.append(path.resolve())
    return (
        tuple(sorted(accepted, key=_path_name_key)),
        tuple(sorted(rejected, key=_path_name_key)),
    )


def _path_name_key(path: Path) -> str:
    return path.name.casefold()


def _mark_duplicate_identities(
    items: list[BatchAcquisitionItem],
) -> list[BatchAcquisitionItem]:
    grouped: defaultdict[tuple[str, int | None, int | None, int | None], list[int]] = defaultdict(
        list
    )
    for index, item in enumerate(items):
        identity = item.identity
        grouped[
            (
                identity.title.casefold(),
                identity.year,
                identity.season,
                identity.episode,
            )
        ].append(index)
    for indexes in grouped.values():
        if len(indexes) < 2:
            continue
        names = ", ".join(Path(items[index].media_path).name for index in indexes)
        for index in indexes:
            if items[index].status != "ready":
                continue
            items[index] = items[index].model_copy(
                update={
                    "status": "ambiguous",
                    "reason": f"Multiple media files have the same inferred identity: {names}",
                }
            )
    return items
