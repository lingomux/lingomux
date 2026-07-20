from __future__ import annotations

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
    if target.exists() and not overwrite:
        raise InvalidInputError(f"Output already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def temporary_sibling(target: Path) -> Path:
    return target.with_name(
        f".{target.stem}.lingomux.tmp.{uuid.uuid4().hex}{target.suffix.lower()}"
    )
