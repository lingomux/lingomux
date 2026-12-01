import os
from dataclasses import replace
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.paths import file_identity, prepare_output, promote_outputs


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


def test_prepare_output_rejects_input_replacement_and_existing_files(tmp_path: Path) -> None:
    target = tmp_path / "output.srt"
    target.write_text("existing", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="cannot replace an input"):
        prepare_output(target, inputs=(target,), overwrite=True)
    with pytest.raises(InvalidInputError, match="already exists"):
        prepare_output(target)


def test_promote_outputs_rejects_invalid_artifact_sets(tmp_path: Path) -> None:
    staged = tmp_path / "staged.txt"
    target = tmp_path / "target.txt"
    staged.write_text("content", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="must be unique"):
        promote_outputs(((staged, target), (staged, target)))
    with pytest.raises(InvalidInputError, match="does not exist"):
        promote_outputs(((tmp_path / "missing.txt", target),))
    with pytest.raises(InvalidInputError, match="cannot equal"):
        promote_outputs(((staged, staged),))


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


def test_promote_outputs_allows_reservation_timestamp_updates(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    staged = tmp_path / "staged.txt"
    target = tmp_path / "target.txt"
    staged.write_text("new content", encoding="utf-8")

    def identity_with_new_change_time(path: Path | str):
        identity = file_identity(Path(path))
        if Path(path).resolve() == target.resolve() and identity.size == 0:
            return replace(identity, changed_ns=identity.changed_ns + 1)
        return identity

    monkeypatch.setattr("lingomux.paths.file_identity", identity_with_new_change_time)

    promote_outputs(((staged, target),))

    assert target.read_text(encoding="utf-8") == "new content"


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
        promote_outputs(((staged_one, target_one), (staged_two, target_two)), overwrite=True)

    assert target_one.read_text(encoding="utf-8") == "old one"
    assert target_two.read_text(encoding="utf-8") == "old two"
    assert not list(tmp_path.glob("*.backup.*"))


def test_promote_outputs_preserves_a_late_target(tmp_path: Path) -> None:
    staged = tmp_path / "staged.txt"
    target = tmp_path / "target.txt"
    staged.write_text("job output", encoding="utf-8")
    prepare_output(target, overwrite=False)
    target.write_text("other process", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        promote_outputs(((staged, target),), overwrite=False)

    assert target.read_text(encoding="utf-8") == "other process"
    assert staged.read_text(encoding="utf-8") == "job output"


def test_promote_outputs_removes_partial_reservations(tmp_path: Path) -> None:
    staged_one = tmp_path / "staged-one.txt"
    staged_two = tmp_path / "staged-two.txt"
    target_one = tmp_path / "one.txt"
    target_two = tmp_path / "two.txt"
    staged_one.write_text("new one", encoding="utf-8")
    staged_two.write_text("new two", encoding="utf-8")
    target_two.write_text("other process", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        promote_outputs(((staged_one, target_one), (staged_two, target_two)))

    assert not target_one.exists()
    assert target_two.read_text(encoding="utf-8") == "other process"


def test_promote_outputs_removes_promoted_files_after_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    staged_one = tmp_path / "staged-one.txt"
    staged_two = tmp_path / "staged-two.txt"
    target_one = tmp_path / "one.txt"
    target_two = tmp_path / "two.txt"
    staged_one.write_text("new one", encoding="utf-8")
    staged_two.write_text("new two", encoding="utf-8")
    real_replace = os.replace
    call_count = 0

    def fail_second_promotion(source: Path, target: Path) -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise OSError("simulated failure")
        real_replace(source, target)

    monkeypatch.setattr("lingomux.paths.os.replace", fail_second_promotion)

    with pytest.raises(InvalidInputError, match="Cannot commit output artifacts"):
        promote_outputs(((staged_one, target_one), (staged_two, target_two)))

    assert not target_one.exists()
    assert not target_two.exists()
    assert staged_two.read_text(encoding="utf-8") == "new two"
