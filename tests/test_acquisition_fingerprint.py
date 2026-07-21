from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.acquisition.fingerprint import (
    OPENSUBTITLES_MINIMUM_BYTES,
    opensubtitles_movie_hash,
)
from lingomux.errors import InvalidInputError


def test_opensubtitles_hash_uses_little_endian_file_edges(tmp_path: Path) -> None:
    media = tmp_path / "sample.mkv"
    head = bytes.fromhex("0102030405060708") + bytes((64 * 1024) - 8)
    tail = bytes.fromhex("0807060504030201") + bytes((64 * 1024) - 8)
    media.write_bytes(head + tail)

    fingerprint = opensubtitles_movie_hash(media)

    assert fingerprint.algorithm == "opensubtitles"
    assert fingerprint.digest == "09090909090b0909"


def test_opensubtitles_hash_pads_leading_zeroes(tmp_path: Path) -> None:
    media = tmp_path / "zeroes.mkv"
    media.write_bytes(bytes(OPENSUBTITLES_MINIMUM_BYTES))

    fingerprint = opensubtitles_movie_hash(media)

    assert fingerprint.digest == "0000000000020000"


def test_opensubtitles_hash_rejects_small_file(tmp_path: Path) -> None:
    media = tmp_path / "small.mkv"
    media.write_bytes(bytes(OPENSUBTITLES_MINIMUM_BYTES - 1))

    with pytest.raises(InvalidInputError, match="requires at least"):
        opensubtitles_movie_hash(media)


def test_opensubtitles_hash_reports_missing_media(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="Cannot read media file metadata"):
        opensubtitles_movie_hash(tmp_path / "missing.mkv")


def test_opensubtitles_hash_reports_read_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "sample.mkv"
    media.write_bytes(bytes(OPENSUBTITLES_MINIMUM_BYTES))

    def fail_open(_path: Path, *_args: object, **_kwargs: object) -> object:
        raise OSError("fixture read failure")

    monkeypatch.setattr(Path, "open", fail_open)

    with pytest.raises(InvalidInputError, match="Cannot read media file for hashing"):
        opensubtitles_movie_hash(media)
