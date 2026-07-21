from __future__ import annotations

import struct
from pathlib import Path

from lingomux.acquisition.models import MediaHash
from lingomux.errors import InvalidInputError

OPENSUBTITLES_CHUNK_BYTES = 64 * 1024
OPENSUBTITLES_MINIMUM_BYTES = OPENSUBTITLES_CHUNK_BYTES * 2
UINT64_MASK = (1 << 64) - 1


def opensubtitles_movie_hash(path: Path) -> MediaHash:
    try:
        size = path.stat().st_size
    except OSError as error:
        raise InvalidInputError(f"Cannot read media file metadata: {path}") from error
    if size < OPENSUBTITLES_MINIMUM_BYTES:
        raise InvalidInputError(
            f"OpenSubtitles hashing requires at least {OPENSUBTITLES_MINIMUM_BYTES} bytes"
        )

    try:
        with path.open("rb") as stream:
            first = stream.read(OPENSUBTITLES_CHUNK_BYTES)
            stream.seek(-OPENSUBTITLES_CHUNK_BYTES, 2)
            last = stream.read(OPENSUBTITLES_CHUNK_BYTES)
    except OSError as error:
        raise InvalidInputError(f"Cannot read media file for hashing: {path}") from error
    if len(first) != OPENSUBTITLES_CHUNK_BYTES or len(last) != OPENSUBTITLES_CHUNK_BYTES:
        raise InvalidInputError("Media file changed while its OpenSubtitles hash was calculated")

    checksum = size
    for (word,) in struct.iter_unpack("<Q", first + last):
        checksum = (checksum + word) & UINT64_MASK
    return MediaHash(algorithm="opensubtitles", digest=f"{checksum:016x}")
