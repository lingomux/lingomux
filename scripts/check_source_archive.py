from __future__ import annotations

import argparse
import tarfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

GENERATED_ROOTS = frozenset(
    {
        ".git",
        ".hypothesis",
        ".package-check",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
    }
)
GENERATED_FILES = frozenset({".coverage", "coverage.xml"})


def generated_archive_members(archive: Path) -> tuple[str, ...]:
    with tarfile.open(archive, mode="r:gz") as package:
        rejected: list[str] = []
        for member in package.getmembers():
            parts = PurePosixPath(member.name.replace("\\", "/")).parts
            if len(parts) < 2:
                continue
            relative = parts[1:]
            if relative[0].casefold() in GENERATED_ROOTS or (
                len(relative) == 1 and relative[0].casefold() in GENERATED_FILES
            ):
                rejected.append(member.name)
        return tuple(rejected)


def check_source_archive(archive: Path) -> None:
    rejected = generated_archive_members(archive)
    if rejected:
        sample = ", ".join(rejected[:3])
        raise ValueError(f"Source archive contains generated files: {sample}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    options = parser.parse_args(argv)
    check_source_archive(options.archive)


if __name__ == "__main__":
    main()
