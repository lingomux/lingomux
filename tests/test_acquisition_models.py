import math

import pytest
from pydantic import ValidationError

from lingomux.acquisition import (
    FrameRate,
    MediaHash,
    MediaIdentity,
    MediaIdentityEvidence,
)


def test_media_identity_records_episode_and_release_evidence() -> None:
    identity = MediaIdentity(
        title="  Example Show  ",
        year=2026,
        season=2,
        episode=4,
        duration_us=2_700_000_000,
        hashes=[MediaHash(digest="a" * 64)],
        release_group=" ExampleGroup ",
        frame_rate=FrameRate(numerator=24_000, denominator=1_001),
        edition=" International cut ",
        evidence=[
            MediaIdentityEvidence(
                field="episode",
                value="S02E04",
                source=" filename ",
                confidence=0.9,
            )
        ],
    )

    assert identity.title == "Example Show"
    assert identity.release_group == "ExampleGroup"
    assert identity.edition == "International cut"
    assert identity.frame_rate is not None
    assert math.isclose(identity.frame_rate.frames_per_second, 23.976, abs_tol=0.001)
    assert identity.evidence[0].source == "filename"


def test_media_identity_sequences_are_immutable() -> None:
    identity = MediaIdentity(
        title="Example",
        hashes=[MediaHash(digest="b" * 64)],
        evidence=[MediaIdentityEvidence(field="title", value="Example", source="file name")],
    )

    assert isinstance(identity.hashes, tuple)
    assert isinstance(identity.evidence, tuple)


def test_media_identity_rejects_duplicate_hash_algorithms() -> None:
    with pytest.raises(ValidationError, match="unique algorithms"):
        MediaIdentity(
            title="Example",
            hashes=[MediaHash(digest="a" * 64), MediaHash(digest="b" * 64)],
        )


@pytest.mark.parametrize("field", ["title", "release_group", "edition"])
def test_media_identity_rejects_blank_text(field: str) -> None:
    values: dict[str, object] = {"title": "Example", field: "   "}

    with pytest.raises(ValidationError):
        MediaIdentity.model_validate(values)


def test_media_identity_rejects_invalid_hashes() -> None:
    with pytest.raises(ValidationError):
        MediaHash(digest="not-a-digest")


def test_media_hash_accepts_opensubtitles_fingerprint() -> None:
    fingerprint = MediaHash(algorithm="opensubtitles", digest="0123456789abcdef")

    assert fingerprint.algorithm == "opensubtitles"


@pytest.mark.parametrize("digest", ["a" * 15, "A" * 16, "g" * 16, "a" * 17])
def test_media_hash_rejects_invalid_opensubtitles_fingerprint(digest: str) -> None:
    with pytest.raises(ValidationError):
        MediaHash(algorithm="opensubtitles", digest=digest)
