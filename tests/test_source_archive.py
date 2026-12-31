from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from scripts.check_source_archive import check_source_archive


def write_archive(path: Path, *members: str) -> None:
    with tarfile.open(path, mode="w:gz") as package:
        for name in members:
            payload = b"fixture"
            item = tarfile.TarInfo(name)
            item.size = len(payload)
            package.addfile(item, io.BytesIO(payload))


def test_source_archive_accepts_project_files(tmp_path: Path) -> None:
    archive = tmp_path / "lingomux.tar.gz"
    write_archive(
        archive,
        "lingomux-0.1.0/pyproject.toml",
        "lingomux-0.1.0/src/lingomux/__init__.py",
    )

    check_source_archive(archive)


@pytest.mark.parametrize(
    "member",
    [
        "lingomux-0.1.0/.package-check/Scripts/python.exe",
        "lingomux-0.1.0/.venv/bin/python",
        "lingomux-0.1.0/coverage.xml",
    ],
)
def test_source_archive_rejects_generated_files(tmp_path: Path, member: str) -> None:
    archive = tmp_path / "lingomux.tar.gz"
    write_archive(archive, member)

    with pytest.raises(ValueError, match="Source archive contains generated files"):
        check_source_archive(archive)
