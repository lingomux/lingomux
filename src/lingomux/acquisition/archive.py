from __future__ import annotations

import hashlib
import stat
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

from lingomux.errors import InvalidInputError
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)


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
    archive_identity: FileIdentity
    archive_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    archive_size_bytes: int = Field(ge=0)
    total_uncompressed_bytes: int = Field(ge=0)
    entries: ImmutableArchiveEntries

    @field_serializer("entries")
    def serialize_entries(self, value: Sequence[ArchiveEntry]) -> list[ArchiveEntry]:
        return list(value)

    @model_validator(mode="after")
    def validate_evidence(self) -> ArchiveInspection:
        if not self.entries:
            raise ValueError("archive inspection must contain at least one entry")
        if self.archive_size_bytes != self.archive_identity.size:
            raise ValueError("archive inspection size must match its file identity")
        if self.total_uncompressed_bytes != sum(entry.size_bytes for entry in self.entries):
            raise ValueError("archive inspection total must match its entries")
        paths = [entry.path.casefold() for entry in self.entries]
        if len(paths) != len(set(paths)):
            raise ValueError("archive inspection entry paths must be unique")
        return self


class ExtractedArchiveEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    archive_path: str
    output_path: str
    size_bytes: int = Field(ge=0)


def _freeze_extracted_entries(
    value: Sequence[ExtractedArchiveEntry],
) -> Sequence[ExtractedArchiveEntry]:
    return tuple(value)


ImmutableExtractedArchiveEntries = Annotated[
    Sequence[ExtractedArchiveEntry], AfterValidator(_freeze_extracted_entries)
]


class ArchiveExtractionResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    archive_path: str
    output_directory: str
    total_bytes: int = Field(ge=0)
    entries: ImmutableExtractedArchiveEntries

    @field_serializer("entries")
    def serialize_entries(
        self,
        value: Sequence[ExtractedArchiveEntry],
    ) -> list[ExtractedArchiveEntry]:
        return list(value)

    @model_validator(mode="after")
    def validate_result(self) -> ArchiveExtractionResult:
        if not self.entries:
            raise ValueError("archive extraction result must contain at least one entry")
        if self.total_bytes != sum(entry.size_bytes for entry in self.entries):
            raise ValueError("archive extraction total must match its entries")
        output_paths = [entry.output_path.casefold() for entry in self.entries]
        if len(output_paths) != len(set(output_paths)):
            raise ValueError("archive extraction output paths must be unique")
        return self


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
        archive_identity = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError(f"Cannot inspect subtitle archive: {source}") from error
    archive_size = archive_identity.size
    if archive_size > rules.maximum_archive_bytes:
        raise InvalidInputError(
            f"Subtitle archive exceeds the {rules.maximum_archive_bytes} byte limit"
        )
    initial_sha256 = _archive_sha256(source)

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
    final_sha256 = _archive_sha256(source)
    if file_identity(source) != archive_identity or final_sha256 != initial_sha256:
        raise InvalidInputError("Subtitle archive changed during inspection")
    return ArchiveInspection(
        archive_path=str(source),
        archive_identity=archive_identity,
        archive_sha256=initial_sha256,
        archive_size_bytes=archive_size,
        total_uncompressed_bytes=total_bytes,
        entries=entries,
    )


def select_subtitle_archive_entry(
    inspection: ArchiveInspection,
    *,
    member_path: str | None = None,
) -> ArchiveEntry:
    if member_path is None:
        if len(inspection.entries) == 1:
            return inspection.entries[0]
        shown = ", ".join(entry.path for entry in inspection.entries[:5])
        if len(inspection.entries) > 5:
            shown = f"{shown}, ..."
        raise InvalidInputError(
            f"Subtitle archive contains multiple files; pass --archive-member with one of: {shown}"
        )

    requested = member_path.strip().replace("\\", "/")
    if not requested:
        raise InvalidInputError("Subtitle archive member path cannot be blank")
    matching = [
        entry for entry in inspection.entries if entry.path.casefold() == requested.casefold()
    ]
    if not matching:
        raise InvalidInputError(f"Subtitle archive member was not found: {requested}")
    return matching[0]


def extract_inspected_subtitle_archive(
    inspection: ArchiveInspection,
    *,
    output_directory: Path,
    overwrite: bool = False,
) -> ArchiveExtractionResult:
    source = Path(inspection.archive_path).resolve()
    _require_archive_identity(
        source,
        inspection.archive_identity,
        inspection.archive_sha256,
    )
    root = output_directory.resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InvalidInputError(f"Cannot create subtitle extraction directory: {root}") from error
    if not root.is_dir():
        raise InvalidInputError(f"Subtitle extraction path is not a directory: {root}")

    prepared: list[tuple[ArchiveEntry, Path, Path]] = []
    for entry in inspection.entries:
        target = _safe_extraction_target(root, entry)
        target = prepare_output(
            target,
            inputs=(source,),
            overwrite=overwrite,
            suffix=entry.suffix,
        )
        prepared.append((entry, target, temporary_sibling(target)))

    streamed_total = 0
    try:
        try:
            with zipfile.ZipFile(source) as archive:
                for entry, _target, temporary in prepared:
                    member = _matching_member(archive, entry)
                    streamed_total += _stream_member(
                        archive,
                        member,
                        temporary,
                        maximum_bytes=entry.size_bytes,
                        remaining_total_bytes=(
                            inspection.total_uncompressed_bytes - streamed_total
                        ),
                    )
        except InvalidInputError:
            raise
        except (OSError, KeyError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile) as error:
            raise InvalidInputError(f"Cannot extract subtitle ZIP archive: {source}") from error

        if streamed_total != inspection.total_uncompressed_bytes:
            raise InvalidInputError("Subtitle archive expanded size changed after inspection")
        _require_archive_identity(
            source,
            inspection.archive_identity,
            inspection.archive_sha256,
        )
        promote_outputs(
            tuple((temporary, target) for _entry, target, temporary in prepared),
            overwrite=overwrite,
        )
    finally:
        for _entry, _target, temporary in prepared:
            temporary.unlink(missing_ok=True)

    return ArchiveExtractionResult(
        archive_path=str(source),
        output_directory=str(root),
        total_bytes=streamed_total,
        entries=[
            ExtractedArchiveEntry(
                archive_path=entry.path,
                output_path=str(target),
                size_bytes=entry.size_bytes,
            )
            for entry, target, _temporary in prepared
        ],
    )


def _safe_extraction_target(root: Path, entry: ArchiveEntry) -> Path:
    relative = PurePosixPath(entry.path)
    candidate = root.joinpath(*relative.parts).resolve()
    if not candidate.is_relative_to(root):
        raise InvalidInputError(
            f"Subtitle archive target escapes extraction directory: {entry.path}"
        )
    return candidate


def _matching_member(archive: zipfile.ZipFile, entry: ArchiveEntry) -> zipfile.ZipInfo:
    member = archive.getinfo(entry.path)
    if member.is_dir() or (
        member.file_size,
        member.compress_size,
        PurePosixPath(member.filename).suffix.lower(),
    ) != (entry.size_bytes, entry.compressed_bytes, entry.suffix):
        raise InvalidInputError(f"Subtitle archive entry changed after inspection: {entry.path}")
    return member


def _stream_member(
    archive: zipfile.ZipFile,
    member: zipfile.ZipInfo,
    temporary: Path,
    *,
    maximum_bytes: int,
    remaining_total_bytes: int,
) -> int:
    written = 0
    try:
        with archive.open(member, "r") as source, temporary.open("xb") as target:
            while True:
                allowed = min(65_536, maximum_bytes - written + 1)
                chunk = source.read(max(1, allowed))
                if not chunk:
                    break
                written += len(chunk)
                if written > maximum_bytes or written > remaining_total_bytes:
                    raise InvalidInputError(
                        f"Subtitle archive entry exceeds its inspected size: {member.filename}"
                    )
                target.write(chunk)
    except FileExistsError as error:
        raise InvalidInputError(
            f"Subtitle extraction staging path already exists: {temporary}"
        ) from error
    if written != maximum_bytes:
        raise InvalidInputError(f"Subtitle archive entry size changed: {member.filename}")
    return written


def _archive_sha256(source: Path) -> str:
    digest = hashlib.sha256()
    try:
        with source.open("rb") as archive:
            for chunk in iter(lambda: archive.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as error:
        raise InvalidInputError("Subtitle archive changed after inspection") from error
    return digest.hexdigest()


def _require_archive_identity(
    source: Path,
    expected: FileIdentity,
    expected_sha256: str,
) -> None:
    try:
        before = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Subtitle archive changed after inspection") from error
    if before != expected:
        raise InvalidInputError("Subtitle archive changed after inspection")
    current_sha256 = _archive_sha256(source)
    try:
        after = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Subtitle archive changed after inspection") from error
    if after != expected or current_sha256 != expected_sha256:
        raise InvalidInputError("Subtitle archive changed after inspection")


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
