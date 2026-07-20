from __future__ import annotations

import os
import uuid
from pathlib import Path

from lingomux.errors import InvalidInputError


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


def promote_outputs(artifacts: tuple[tuple[Path, Path], ...]) -> None:
    resolved = tuple((staged.resolve(), target.resolve()) for staged, target in artifacts)
    targets = [target for _, target in resolved]
    if len(targets) != len(set(targets)):
        raise InvalidInputError("Output artifact paths must be unique")
    for staged, target in resolved:
        if not staged.is_file():
            raise InvalidInputError(f"Staged output does not exist: {staged}")
        if staged == target:
            raise InvalidInputError("Staged output path cannot equal its final path")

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
