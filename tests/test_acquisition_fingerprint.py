from pathlib import Path

import pytest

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
