from pathlib import Path

from pytest import MonkeyPatch, mark, raises

from lingomux.acquisition.identity import media_identity_from_name, media_identity_from_path
from lingomux.errors import InvalidInputError


def test_media_identity_reads_common_episode_filename() -> None:
    identity = media_identity_from_path(Path("Example.Show.S02E03.1080p.WEB.mkv"))

    assert identity.title == "Example Show"
    assert identity.season == 2
    assert identity.episode == 3
    assert identity.year is None


@mark.parametrize(
    ("file_name", "title", "season", "episode"),
    [
        ("Example.Show.2x03.1080p.WEB.mkv", "Example Show", 2, 3),
        ("Example Show - 02x003 - Episode Title.mp4", "Example Show", 2, 3),
        ("Example.Show.Season.2.Episode.3.WEB.mkv", "Example Show", 2, 3),
        ("Example_Show_Season_02_Ep_003.mkv", "Example Show", 2, 3),
    ],
)
def test_media_identity_reads_alternate_episode_filenames(
    file_name: str,
    title: str,
    season: int,
    episode: int,
) -> None:
    identity = media_identity_from_path(Path(file_name))

    assert identity.title == title
    assert identity.season == season
    assert identity.episode == episode


def test_media_identity_reads_film_year() -> None:
    identity = media_identity_from_path(Path("Example.Film.2026.2160p.mkv"))

    assert identity.title == "Example Film"
    assert identity.year == 2026


def test_media_identity_prefers_command_options() -> None:
    identity = media_identity_from_path(
        Path("Wrong.Name.2025.mkv"),
        title="Correct Name",
        year=2026,
        season=0,
        episode=1,
    )

    assert identity.title == "Correct Name"
    assert identity.year == 2026
    assert identity.season == 0
    assert identity.episode == 1
    assert all(item.source == "command option" for item in identity.evidence)


def test_media_identity_accepts_name_without_file() -> None:
    identity = media_identity_from_name(
        "  Example Show  ",
        year=2026,
        season=2,
        episode=3,
    )

    assert identity.title == "Example Show"
    assert identity.year == 2026
    assert identity.season == 2
    assert identity.episode == 3
    assert all(item.source == "command option" for item in identity.evidence)


def test_media_identity_rejects_blank_name() -> None:
    with raises(ValueError):
        media_identity_from_name("   ")


def test_media_identity_can_include_file_fingerprint(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(bytes(128 * 1024))

    identity = media_identity_from_path(media, include_fingerprint=True)

    assert identity.file_size_bytes == 128 * 1024
    assert identity.hashes[0].algorithm == "opensubtitles"
    assert identity.hashes[0].digest == "0000000000020000"


def test_media_identity_reports_metadata_race(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    def is_file(_path: Path) -> bool:
        return True

    monkeypatch.setattr(Path, "is_file", is_file)

    def fail_stat(_path: Path) -> object:
        raise OSError("fixture metadata failure")

    monkeypatch.setattr(Path, "stat", fail_stat)

    with raises(InvalidInputError, match="Cannot read media file metadata"):
        media_identity_from_path(media, include_fingerprint=True)
