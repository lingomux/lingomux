from __future__ import annotations

import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from lingomux.errors import InvalidInputError


@dataclass(frozen=True, slots=True)
class FileIdentity:
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int


def file_identity(path: Path) -> FileIdentity:
    try:
        details = path.stat()
    except OSError as error:
        raise InvalidInputError(f"Cannot inspect file: {path}") from error
    if not stat.S_ISREG(details.st_mode):
        raise InvalidInputError(f"Path is not a regular file: {path}")
    return _identity_from_stat(details)


def prepare_output(
    path: Path,
    *,
    inputs: tuple[Path, ...] = (),
    overwrite: bool = False,
    suffix: str | None = None,
) -> Path:
    target = path.resolve()
    if suffix is not None and target.suffix.lower() != suffix.lower():
        raise InvalidInputError(f"Output must use the {suffix} extension: {target}")
    resolved_inputs = {item.resolve() for item in inputs}
    if target in resolved_inputs:
        raise InvalidInputError("Output path cannot replace an input file")
    if target.exists() and not target.is_file():
        raise InvalidInputError(f"Output path is not a regular file: {target}")
    if target.exists() and not overwrite:
        raise InvalidInputError(f"Output already exists: {target}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InvalidInputError(f"Cannot create output directory: {target.parent}") from error
    return target


def temporary_sibling(target: Path) -> Path:
    return target.with_name(
        f".{target.stem}.lingomux.tmp.{uuid.uuid4().hex}{target.suffix.lower()}"
    )


def promote_outputs(
    artifacts: tuple[tuple[Path, Path], ...],
    *,
    overwrite: bool = False,
) -> None:
    resolved = tuple((staged.resolve(), target.resolve()) for staged, target in artifacts)
    targets = [target for _, target in resolved]
    if len(targets) != len(set(targets)):
        raise InvalidInputError("Output artifact paths must be unique")
    for staged, target in resolved:
        if not staged.is_file():
            raise InvalidInputError(f"Staged output does not exist: {staged}")
        if staged == target:
            raise InvalidInputError("Staged output path cannot equal its final path")

    if not overwrite:
        _promote_reserved_outputs(resolved)
        return

    backups: dict[Path, Path] = {}
    promoted: list[Path] = []
    try:
        for _, target in resolved:
            if target.exists():
                backup = target.with_name(f".{target.name}.lingomux.backup.{uuid.uuid4().hex}")
                os.replace(target, backup)
                backups[target] = backup
        for staged, target in resolved:
            os.replace(staged, target)
            promoted.append(target)
    except OSError as error:
        rollback_failed = False
        for target in reversed(promoted):
            try:
                target.unlink(missing_ok=True)
            except OSError:
                rollback_failed = True
        for target, backup in reversed(tuple(backups.items())):
            try:
                if backup.exists():
                    os.replace(backup, target)
            except OSError:
                rollback_failed = True
        detail = " and recovery was incomplete" if rollback_failed else ""
        raise InvalidInputError(f"Cannot commit output artifacts{detail}") from error

    for backup in backups.values():
        try:
            backup.unlink(missing_ok=True)
        except OSError:
            pass


def _promote_reserved_outputs(artifacts: tuple[tuple[Path, Path], ...]) -> None:
    staged_identities = {target: file_identity(staged) for staged, target in artifacts}
    reservations: dict[Path, FileIdentity] = {}
    promoted: set[Path] = set()
    try:
        for _, target in artifacts:
            try:
                descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError as error:
                raise InvalidInputError(
                    f"Output appeared while the job was running: {target}"
                ) from error
            try:
                reservations[target] = _identity_from_stat(os.fstat(descriptor))
            finally:
                os.close(descriptor)

        for staged, target in artifacts:
            if not _same_owned_file(file_identity(target), reservations[target]):
                raise InvalidInputError(f"Output reservation changed unexpectedly: {target}")
            os.replace(staged, target)
            promoted.add(target)
    except (InvalidInputError, OSError) as error:
        recovery_failed = False
        for target, reservation_identity in reversed(tuple(reservations.items())):
            expected = staged_identities[target] if target in promoted else reservation_identity
            try:
                current = file_identity(target) if target.exists() else None
                if current is not None and _same_owned_file(current, expected):
                    target.unlink()
            except (InvalidInputError, OSError):
                recovery_failed = True
        if isinstance(error, InvalidInputError) and not recovery_failed:
            raise
        detail = " and recovery was incomplete" if recovery_failed else ""
        raise InvalidInputError(f"Cannot commit output artifacts{detail}") from error


def _identity_from_stat(details: os.stat_result) -> FileIdentity:
    return FileIdentity(
        device=details.st_dev,
        inode=details.st_ino,
        size=details.st_size,
        modified_ns=details.st_mtime_ns,
        changed_ns=details.st_ctime_ns,
    )


def _same_owned_file(current: FileIdentity, expected: FileIdentity) -> bool:
    return (
        current.device == expected.device
        and current.inode == expected.inode
        and current.size == expected.size
    )
