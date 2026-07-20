from __future__ import annotations

import stat
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer

from lingomux.errors import InvalidInputError


def _freeze_entries(value: Sequence[ArchiveEntry]) -> Sequence[ArchiveEntry]:
    return tuple(value)


class ArchivePolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    maximum_archive_bytes: int = Field(default=50_000_000, gt=0)
    maximum_entries: int = Field(default=100, gt=0)
    maximum_entry_bytes: int = Field(default=10_000_000, gt=0)
    maximum_total_bytes: int = Field(default=100_000_000, gt=0)
    maximum_compression_ratio: float = Field(default=100, gt=0, allow_inf_nan=False)
    maximum_path_depth: int = Field(default=2, gt=0)
    maximum_path_characters: int = Field(default=500, gt=0)
    allowed_suffixes: frozenset[str] = frozenset({".srt", ".ass", ".ssa", ".vtt"})


class ArchiveEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str
    size_bytes: int = Field(ge=0)
    compressed_bytes: int = Field(ge=0)
    suffix: str


ImmutableArchiveEntries = Annotated[Sequence[ArchiveEntry], AfterValidator(_freeze_entries)]


class ArchiveInspection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    archive_path: str
    archive_size_bytes: int = Field(ge=0)
    total_uncompressed_bytes: int = Field(ge=0)
    entries: ImmutableArchiveEntries

    @field_serializer("entries")
    def serialize_entries(self, value: Sequence[ArchiveEntry]) -> list[ArchiveEntry]:
        return list(value)


def inspect_subtitle_archive(
    path: Path,
    *,
    policy: ArchivePolicy | None = None,
) -> ArchiveInspection:
    rules = policy or ArchivePolicy()
    source = path.resolve()
    if source.suffix.lower() != ".zip":
        raise InvalidInputError("Subtitle archive must use the .zip extension")
    try:
        archive_size = source.stat().st_size
    except OSError as error:
        raise InvalidInputError(f"Cannot inspect subtitle archive: {source}") from error
    if archive_size > rules.maximum_archive_bytes:
        raise InvalidInputError(
            f"Subtitle archive exceeds the {rules.maximum_archive_bytes} byte limit"
        )

    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as error:
        raise InvalidInputError(f"Cannot read subtitle ZIP archive: {source}") from error

    if len(members) > rules.maximum_entries:
        raise InvalidInputError(f"Subtitle archive exceeds the {rules.maximum_entries} entry limit")
    entries: list[ArchiveEntry] = []
    seen_paths: set[str] = set()
    total_bytes = 0
    for member in members:
        if member.is_dir():
            continue
        normalized_path = _validated_member_path(member, rules)
        folded_path = normalized_path.casefold()
        if folded_path in seen_paths:
            raise InvalidInputError(f"Subtitle archive repeats a path: {normalized_path}")
        seen_paths.add(folded_path)
        _validate_member_size(member, rules)
        total_bytes += member.file_size
        if total_bytes > rules.maximum_total_bytes:
            raise InvalidInputError(
                f"Subtitle archive exceeds the {rules.maximum_total_bytes} byte expanded limit"
            )
        suffix = PurePosixPath(normalized_path).suffix.lower()
        entries.append(
            ArchiveEntry(
                path=normalized_path,
                size_bytes=member.file_size,
                compressed_bytes=member.compress_size,
                suffix=suffix,
            )
        )
    if not entries:
        raise InvalidInputError("Subtitle archive contains no supported subtitle files")
    return ArchiveInspection(
        archive_path=str(source),
        archive_size_bytes=archive_size,
        total_uncompressed_bytes=total_bytes,
        entries=entries,
    )


def _validated_member_path(member: zipfile.ZipInfo, policy: ArchivePolicy) -> str:
    name = member.filename
    if (
        not name
        or "\\" in name
        or ":" in name
        or len(name) > policy.maximum_path_characters
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
    ):
        raise InvalidInputError("Subtitle archive contains an unsafe path")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or len(path.parts) > policy.maximum_path_depth:
        raise InvalidInputError(f"Subtitle archive contains an unsafe path: {name}")
    if path.as_posix() != name:
        raise InvalidInputError(f"Subtitle archive contains an unsafe path: {name}")
    if len(path.parts) == 0 or any(part in {"", "."} for part in path.parts):
        raise InvalidInputError(f"Subtitle archive contains an unsafe path: {name}")
    if any(_unsafe_windows_name(part) for part in path.parts):
        raise InvalidInputError(f"Subtitle archive contains an unsafe path: {name}")
    suffix = path.suffix.lower()
    if suffix not in policy.allowed_suffixes:
        raise InvalidInputError(f"Subtitle archive contains an unsupported file: {name}")
    unix_mode = member.external_attr >> 16
    if stat.S_ISLNK(unix_mode):
        raise InvalidInputError(f"Subtitle archive contains a symbolic link: {name}")
    if member.flag_bits & 0x1:
        raise InvalidInputError(f"Subtitle archive contains an encrypted file: {name}")
    return path.as_posix()


def _unsafe_windows_name(value: str) -> bool:
    if value.endswith((" ", ".")):
        return True
    stem = value.partition(".")[0].casefold()
    reserved = {"con", "prn", "aux", "nul"}
    reserved.update(f"com{number}" for number in range(1, 10))
    reserved.update(f"lpt{number}" for number in range(1, 10))
    return stem in reserved


def _validate_member_size(member: zipfile.ZipInfo, policy: ArchivePolicy) -> None:
    if member.file_size == 0:
        raise InvalidInputError(f"Subtitle archive contains an empty file: {member.filename}")
    if member.file_size > policy.maximum_entry_bytes:
        raise InvalidInputError(
            f"Subtitle archive entry exceeds the {policy.maximum_entry_bytes} byte limit: "
            f"{member.filename}"
        )
    if member.compress_size == 0:
        raise InvalidInputError(f"Subtitle archive entry has an unsafe ratio: {member.filename}")
    ratio = member.file_size / member.compress_size
    if ratio > policy.maximum_compression_ratio:
        raise InvalidInputError(
            f"Subtitle archive entry exceeds the {policy.maximum_compression_ratio:g} "
            f"compression ratio: {member.filename}"
        )
