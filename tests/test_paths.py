import os
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.paths import prepare_output, promote_outputs


def test_prepare_output_rejects_an_existing_directory(tmp_path: Path) -> None:
    target = tmp_path / "output.srt"
    target.mkdir()

    with pytest.raises(InvalidInputError, match="not a regular file"):
        prepare_output(target, overwrite=True, suffix=".srt")


def test_prepare_output_wraps_parent_creation_errors(tmp_path: Path) -> None:
    parent = tmp_path / "not-a-directory"
    parent.write_text("file", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="Cannot create output directory"):
        prepare_output(parent / "output.srt", suffix=".srt")


def test_promote_outputs_commits_every_staged_file(tmp_path: Path) -> None:
    staged_one = tmp_path / "staged-one.txt"
    staged_two = tmp_path / "staged-two.txt"
    target_one = tmp_path / "one.txt"
    target_two = tmp_path / "two.txt"
    staged_one.write_text("new one", encoding="utf-8")
    staged_two.write_text("new two", encoding="utf-8")

    promote_outputs(((staged_one, target_one), (staged_two, target_two)))

    assert target_one.read_text(encoding="utf-8") == "new one"
    assert target_two.read_text(encoding="utf-8") == "new two"
    assert not staged_one.exists()
    assert not staged_two.exists()


def test_promote_outputs_restores_old_files_on_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    staged_one = tmp_path / "staged-one.txt"
    staged_two = tmp_path / "staged-two.txt"
    target_one = tmp_path / "one.txt"
    target_two = tmp_path / "two.txt"
    staged_one.write_text("new one", encoding="utf-8")
    staged_two.write_text("new two", encoding="utf-8")
    target_one.write_text("old one", encoding="utf-8")
    target_two.write_text("old two", encoding="utf-8")
    real_replace = os.replace

    def fail_second_promotion(source: Path, target: Path) -> None:
        if Path(source) == staged_two.resolve() and Path(target) == target_two.resolve():
            raise OSError("fixture promotion failure")
        real_replace(source, target)

    monkeypatch.setattr("lingomux.paths.os.replace", fail_second_promotion)

    with pytest.raises(InvalidInputError, match="Cannot commit output artifacts"):
        promote_outputs(((staged_one, target_one), (staged_two, target_two)))

    assert target_one.read_text(encoding="utf-8") == "old one"
    assert target_two.read_text(encoding="utf-8") == "old two"
    assert not list(tmp_path.glob("*.backup.*"))
