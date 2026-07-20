from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from lingomux.acquisition.archive import ArchivePolicy, inspect_subtitle_archive
from lingomux.errors import InvalidInputError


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
