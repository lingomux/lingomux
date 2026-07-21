from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest import MonkeyPatch

from lingomux.acquisition.archive import (
    ArchiveEntry,
    ArchiveInspection,
    ArchivePolicy,
    extract_inspected_subtitle_archive,
    inspect_subtitle_archive,
    select_subtitle_archive_entry,
)
from lingomux.errors import InvalidInputError
from lingomux.paths import FileIdentity, promote_outputs


def write_zip(path: Path, entries: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return path


def test_archive_inspection_accepts_supported_subtitles(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {
            "release/episode.en.srt": "1\n00:00:00,000 --> 00:00:01,000\nText\n",
            "release/episode.fa.vtt": "WEBVTT\n",
        },
    )

    report = inspect_subtitle_archive(path)

    assert [entry.suffix for entry in report.entries] == [".srt", ".vtt"]
    assert report.total_uncompressed_bytes > 0
    assert isinstance(report.entries, tuple)


def test_archive_member_selection_accepts_a_single_entry(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.fa.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)

    selected = select_subtitle_archive_entry(inspection)

    assert selected.path == "episode.fa.srt"


def test_archive_member_selection_requires_a_choice_for_multiple_entries(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {"episode.en.srt": "English", "release/episode.fa.srt": "Persian"},
    )
    inspection = inspect_subtitle_archive(path)

    with pytest.raises(InvalidInputError, match="episode.en.srt, release/episode.fa.srt"):
        select_subtitle_archive_entry(inspection)

    selected = select_subtitle_archive_entry(
        inspection,
        member_path=r"RELEASE\EPISODE.FA.SRT",
    )
    assert selected.path == "release/episode.fa.srt"


def test_archive_member_selection_bounds_its_choice_list(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {f"episode.{index}.srt": "Subtitle" for index in range(6)},
    )
    inspection = inspect_subtitle_archive(path)

    with pytest.raises(InvalidInputError) as captured:
        select_subtitle_archive_entry(inspection)

    assert "episode.4.srt, ..." in str(captured.value)
    assert "episode.5.srt" not in str(captured.value)


def test_archive_member_selection_rejects_unknown_and_blank_paths(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.fa.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)

    with pytest.raises(InvalidInputError, match="cannot be blank"):
        select_subtitle_archive_entry(inspection, member_path="  ")
    with pytest.raises(InvalidInputError, match="was not found"):
        select_subtitle_archive_entry(inspection, member_path="episode.en.srt")


@pytest.mark.parametrize(
    "name",
    [
        "../escape.srt",
        "/absolute.srt",
        "a/b/c.srt",
        "folder/./file.srt",
        "folder//file.srt",
        "C:/escape.srt",
        "CON.srt",
        "trailing./file.srt",
        "line\nbreak.srt",
    ],
)
def test_archive_inspection_rejects_unsafe_paths(tmp_path: Path, name: str) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {name: "Text"})

    with pytest.raises(InvalidInputError, match="unsafe path"):
        inspect_subtitle_archive(path)


def test_archive_inspection_rejects_unsupported_files(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"run.exe": "payload"})

    with pytest.raises(InvalidInputError, match="unsupported file"):
        inspect_subtitle_archive(path)


def test_archive_inspection_rejects_duplicate_casefolded_paths(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {"Episode.srt": "First", "episode.srt": "Second"},
    )

    with pytest.raises(InvalidInputError, match="repeats a path"):
        inspect_subtitle_archive(path)


def test_archive_inspection_enforces_entry_and_total_limits(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {"one.srt": "12345", "two.srt": "67890"},
    )

    with pytest.raises(InvalidInputError, match="entry limit"):
        inspect_subtitle_archive(path, policy=ArchivePolicy(maximum_entries=1))
    with pytest.raises(InvalidInputError, match="expanded limit"):
        inspect_subtitle_archive(path, policy=ArchivePolicy(maximum_total_bytes=9))
    with pytest.raises(InvalidInputError, match="entry exceeds"):
        inspect_subtitle_archive(path, policy=ArchivePolicy(maximum_entry_bytes=4))


def test_archive_inspection_enforces_compression_ratio(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"large.srt": "A" * 10_000})

    with pytest.raises(InvalidInputError, match="compression ratio"):
        inspect_subtitle_archive(path, policy=ArchivePolicy(maximum_compression_ratio=2))


def test_archive_inspection_rejects_symbolic_links(tmp_path: Path) -> None:
    path = tmp_path / "subtitles.zip"
    member = zipfile.ZipInfo("linked.srt")
    member.create_system = 3
    member.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, "target.srt")

    with pytest.raises(InvalidInputError, match="symbolic link"):
        inspect_subtitle_archive(path)


def test_archive_inspection_rejects_empty_archives(tmp_path: Path) -> None:
    path = tmp_path / "subtitles.zip"
    with zipfile.ZipFile(path, "w"):
        pass

    with pytest.raises(InvalidInputError, match="no supported subtitle"):
        inspect_subtitle_archive(path)


def test_archive_inspection_rejects_empty_subtitle_files(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"empty.srt": ""})

    with pytest.raises(InvalidInputError, match="empty file"):
        inspect_subtitle_archive(path)


def test_archive_inspection_requires_zip_extension(tmp_path: Path) -> None:
    path = tmp_path / "subtitles.bin"
    path.write_bytes(b"not a zip")

    with pytest.raises(InvalidInputError, match=r"\.zip extension"):
        inspect_subtitle_archive(path)


def test_inspected_archive_extracts_transactionally(tmp_path: Path) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {
            "release/episode.en.srt": "English subtitle",
            "episode.fa.vtt": "WEBVTT\n\n00:00.000 --> 00:01.000\nPersian",
        },
    )
    inspection = inspect_subtitle_archive(path)
    output_directory = tmp_path / "output"

    result = extract_inspected_subtitle_archive(
        inspection,
        output_directory=output_directory,
    )

    assert (output_directory / "release" / "episode.en.srt").read_text() == "English subtitle"
    assert (output_directory / "episode.fa.vtt").read_text().startswith("WEBVTT")
    assert result.total_bytes == inspection.total_uncompressed_bytes
    assert isinstance(result.entries, tuple)
    assert [entry.archive_path for entry in result.entries] == [
        "release/episode.en.srt",
        "episode.fa.vtt",
    ]
    with pytest.raises(ValidationError):
        result.total_bytes = 0
    with pytest.raises(ValidationError):
        result.entries[0].output_path = "changed"


def test_extraction_rejects_archive_changed_since_inspection(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "First"})
    inspection = inspect_subtitle_archive(path)
    write_zip(path, {"episode.srt": "Other"})

    with pytest.raises(InvalidInputError, match="changed after inspection"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=tmp_path / "output",
        )

    assert not list((tmp_path / "output").rglob("*.srt"))


def test_extraction_rechecks_archive_before_publication(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)
    changed_identity = replace(
        inspection.archive_identity,
        modified_ns=inspection.archive_identity.modified_ns + 1,
    )
    checks = 0

    def changing_identity(_path: Path) -> FileIdentity:
        nonlocal checks
        checks += 1
        return inspection.archive_identity if checks <= 2 else changed_identity

    monkeypatch.setattr("lingomux.acquisition.archive.file_identity", changing_identity)
    output_directory = tmp_path / "output"

    with pytest.raises(InvalidInputError, match="changed after inspection"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=output_directory,
        )

    assert checks == 3
    assert not (output_directory / "episode.srt").exists()
    assert not list(output_directory.rglob(".*.lingomux.tmp.*"))


def test_extraction_enforces_streamed_entry_size(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)

    def oversized_read(_source: zipfile.ZipExtFile, size: int = -1) -> bytes:
        return b"x" * max(2, size)

    monkeypatch.setattr(zipfile.ZipExtFile, "read", oversized_read)
    output_directory = tmp_path / "output"

    with pytest.raises(InvalidInputError, match="exceeds its inspected size"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=output_directory,
        )

    assert not (output_directory / "episode.srt").exists()
    assert not list(output_directory.rglob(".*.lingomux.tmp.*"))


def test_extraction_rejects_a_forged_escaping_target(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"../escape.srt": "Subtitle"})
    with zipfile.ZipFile(path) as archive:
        member = archive.infolist()[0]
    inspection = ArchiveInspection(
        archive_path=str(path.resolve()),
        archive_identity=FileIdentity(
            device=path.stat().st_dev,
            inode=path.stat().st_ino,
            size=path.stat().st_size,
            modified_ns=path.stat().st_mtime_ns,
            changed_ns=path.stat().st_ctime_ns,
        ),
        archive_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        archive_size_bytes=path.stat().st_size,
        total_uncompressed_bytes=member.file_size,
        entries=[
            ArchiveEntry(
                path="../escape.srt",
                size_bytes=member.file_size,
                compressed_bytes=member.compress_size,
                suffix=".srt",
            )
        ],
    )

    with pytest.raises(InvalidInputError, match="escapes extraction directory"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=tmp_path / "output",
        )

    assert not (tmp_path / "escape.srt").exists()


def test_extraction_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)
    output_directory = tmp_path / "output"
    target = output_directory / "episode.srt"

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        target.write_text("late output", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr(
        "lingomux.acquisition.archive.promote_outputs",
        race_before_promotion,
    )

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=output_directory,
        )

    assert target.read_text(encoding="utf-8") == "late output"
    assert not list(output_directory.rglob(".*.lingomux.tmp.*"))


def test_extraction_replaces_existing_files_with_explicit_overwrite(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "New subtitle"})
    inspection = inspect_subtitle_archive(path)
    output_directory = tmp_path / "output"
    output_directory.mkdir()
    target = output_directory / "episode.srt"
    target.write_text("Old subtitle", encoding="utf-8")

    extract_inspected_subtitle_archive(
        inspection,
        output_directory=output_directory,
        overwrite=True,
    )

    assert target.read_text(encoding="utf-8") == "New subtitle"
    assert not list(output_directory.rglob(".*.lingomux.backup.*"))


def test_extraction_rolls_back_overwrite_after_late_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    path = write_zip(
        tmp_path / "subtitles.zip",
        {"one.srt": "New one", "two.srt": "New two"},
    )
    inspection = inspect_subtitle_archive(path)
    output_directory = tmp_path / "output"
    output_directory.mkdir()
    first = output_directory / "one.srt"
    second = output_directory / "two.srt"
    first.write_text("Old one", encoding="utf-8")
    second.write_text("Old two", encoding="utf-8")
    real_replace = os.replace
    staged_moves = 0

    def fail_second_staged_move(source: Path | str, target: Path | str) -> None:
        nonlocal staged_moves
        if ".lingomux.tmp." in Path(source).name:
            staged_moves += 1
            if staged_moves == 2:
                raise OSError("fixture promotion failure")
        real_replace(source, target)

    monkeypatch.setattr("lingomux.paths.os.replace", fail_second_staged_move)

    with pytest.raises(InvalidInputError, match="Cannot commit output artifacts"):
        extract_inspected_subtitle_archive(
            inspection,
            output_directory=output_directory,
            overwrite=True,
        )

    assert first.read_text(encoding="utf-8") == "Old one"
    assert second.read_text(encoding="utf-8") == "Old two"
    assert not list(output_directory.rglob(".*.lingomux.tmp.*"))
    assert not list(output_directory.rglob(".*.lingomux.backup.*"))


def test_archive_inspection_rejects_inconsistent_evidence(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)
    document = inspection.model_dump()

    document["total_uncompressed_bytes"] = inspection.total_uncompressed_bytes + 1
    with pytest.raises(ValidationError, match="total must match"):
        ArchiveInspection.model_validate(document)

    document = inspection.model_dump()
    document["entries"] = []
    document["total_uncompressed_bytes"] = 0
    with pytest.raises(ValidationError, match="at least one entry"):
        ArchiveInspection.model_validate(document)


def test_archive_extraction_result_rejects_inconsistent_entries(tmp_path: Path) -> None:
    path = write_zip(tmp_path / "subtitles.zip", {"episode.srt": "Subtitle"})
    inspection = inspect_subtitle_archive(path)
    result = extract_inspected_subtitle_archive(
        inspection,
        output_directory=tmp_path / "output",
    )
    document = result.model_dump()
    document["total_bytes"] = result.total_bytes + 1

    with pytest.raises(ValidationError, match="total must match"):
        type(result).model_validate(document)
