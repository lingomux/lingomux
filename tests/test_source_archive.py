from __future__ import annotations

import io
import subprocess
import sys
import tarfile
from pathlib import Path


def write_archive(path: Path, *members: str) -> None:
    with tarfile.open(path, mode="w:gz") as package:
        for name in members:
            payload = b"fixture"
            item = tarfile.TarInfo(name)
            item.size = len(payload)
            package.addfile(item, io.BytesIO(payload))


def check_archive(path: Path) -> subprocess.CompletedProcess[str]:
    repository = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "scripts/check_source_archive.py", str(path)],
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
    )


def test_source_archive_accepts_project_files(tmp_path: Path) -> None:
    archive = tmp_path / "lingomux.tar.gz"
    write_archive(
        archive,
        "lingomux-0.1.0/pyproject.toml",
        "lingomux-0.1.0/src/lingomux/__init__.py",
    )

    result = check_archive(archive)

    assert result.returncode == 0


def test_source_archive_rejects_generated_files(tmp_path: Path) -> None:
    archive = tmp_path / "lingomux.tar.gz"
    write_archive(
        archive,
        "lingomux-0.1.0/.package-check/Scripts/python.exe",
        "lingomux-0.1.0/.venv/bin/python",
        "lingomux-0.1.0/coverage.xml",
    )

    result = check_archive(archive)

    assert result.returncode != 0
    assert "Source archive contains generated files" in result.stderr
