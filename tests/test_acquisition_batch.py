from pathlib import Path

import pytest

from lingomux.acquisition import (
    SUPPORTED_BATCH_MEDIA_SUFFIXES,
    plan_directory_acquisition,
)
from lingomux.errors import InvalidInputError


def write_srt(path: Path) -> None:
    path.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
        encoding="utf-8",
    )


def test_batch_plan_discovers_supported_media_in_stable_order(tmp_path: Path) -> None:
    (tmp_path / "Season 02").mkdir()
    (tmp_path / "Season 02" / "Show.S02E02.webm").write_bytes(b"fixture")
    (tmp_path / "Show.S01E01.MKV").write_bytes(b"fixture")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")

    plan = plan_directory_acquisition(tmp_path, language="fa")

    assert [Path(item.media_path).name for item in plan.items] == [
        "Show.S02E02.webm",
        "Show.S01E01.MKV",
    ]
    assert plan.ready_count == 2
    assert plan.accepted_count == 0
    assert plan.ambiguous_count == 0
    assert plan.items[0].identity.season == 2
    assert ".webm" in SUPPORTED_BATCH_MEDIA_SUFFIXES


def test_batch_plan_discovers_legacy_and_pro_containers(tmp_path: Path) -> None:
    names = (
        "Archive.S01E01.VOB",
        "Camera.S01E02.mod",
        "Film.S01E03.rmvb",
        "Master.S01E04.mxf",
        "Mobile.S01E05.3g2",
        "Recording.S01E06.wtv",
    )
    for name in names:
        (tmp_path / name).write_bytes(b"fixture")

    plan = plan_directory_acquisition(tmp_path, language="fa")

    assert {Path(item.media_path).name for item in plan.items} == set(names)
    assert plan.ready_count == len(names)
    assert {".3g2", ".mod", ".mxf", ".rmvb", ".vob", ".wtv"}.issubset(
        SUPPORTED_BATCH_MEDIA_SUFFIXES
    )


def test_batch_plan_can_limit_discovery_to_one_directory(tmp_path: Path) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "Show.S01E02.mkv").write_bytes(b"fixture")
    (tmp_path / "Show.S01E01.mkv").write_bytes(b"fixture")

    plan = plan_directory_acquisition(tmp_path, language="fa", recursive=False)

    assert len(plan.items) == 1
    assert Path(plan.items[0].media_path).name == "Show.S01E01.mkv"


def test_batch_plan_preserves_relative_output_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    output = tmp_path / "output"
    season = source / "Season 01"
    season.mkdir(parents=True)
    media = season / "Show.S01E01.mkv"
    media.write_bytes(b"fixture")

    plan = plan_directory_acquisition(source, language="fa", output_directory=output)

    assert plan.output_directory == str(output.resolve())
    assert plan.items[0].output_directory == str((output / "Season 01").resolve())
    assert not output.exists()


def test_batch_plan_skips_a_validated_existing_subtitle(tmp_path: Path) -> None:
    media = tmp_path / "Show.S01E01.mkv"
    media.write_bytes(b"fixture")
    subtitle = tmp_path / "Show.S01E01.fa.srt"
    write_srt(subtitle)

    plan = plan_directory_acquisition(tmp_path, language="fa")

    item = plan.items[0]
    assert item.status == "accepted"
    assert item.accepted_outputs == (str(subtitle.resolve()),)
    assert plan.accepted_count == 1


def test_batch_plan_quarantines_an_invalid_existing_subtitle(tmp_path: Path) -> None:
    media = tmp_path / "Show.S01E01.mkv"
    media.write_bytes(b"fixture")
    (tmp_path / "Show.S01E01.fa.srt").write_text("broken", encoding="utf-8")

    plan = plan_directory_acquisition(tmp_path, language="fa")

    item = plan.items[0]
    assert item.status == "ambiguous"
    assert "could not be validated" in (item.reason or "")


def test_batch_plan_quarantines_duplicate_episode_identities(tmp_path: Path) -> None:
    first = tmp_path / "Show.S01E01.720p.mkv"
    second = tmp_path / "Show.S01E01.1080p.mp4"
    first.write_bytes(b"fixture")
    second.write_bytes(b"fixture")

    plan = plan_directory_acquisition(tmp_path, language="fa")

    assert plan.ambiguous_count == 2
    assert all(item.status == "ambiguous" for item in plan.items)
    assert all("same inferred identity" in (item.reason or "") for item in plan.items)


def test_batch_plan_does_not_fetch_a_duplicate_of_an_accepted_episode(tmp_path: Path) -> None:
    accepted = tmp_path / "Show.S01E01.720p.mkv"
    duplicate = tmp_path / "Show.S01E01.1080p.mp4"
    accepted.write_bytes(b"fixture")
    duplicate.write_bytes(b"fixture")
    write_srt(tmp_path / "Show.S01E01.720p.fa.srt")

    plan = plan_directory_acquisition(tmp_path, language="fa")

    assert plan.accepted_count == 1
    assert plan.ambiguous_count == 1
    duplicate_item = next(item for item in plan.items if Path(item.media_path) == duplicate)
    assert duplicate_item.status == "ambiguous"
    assert "same inferred identity" in (duplicate_item.reason or "")


def test_batch_plan_excludes_a_nested_output_tree(tmp_path: Path) -> None:
    media = tmp_path / "Show.S01E01.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "output"
    output.mkdir()
    (output / "Old.S01E01.mkv").write_bytes(b"fixture")

    plan = plan_directory_acquisition(tmp_path, language="fa", output_directory=output)

    assert len(plan.items) == 1
    assert Path(plan.items[0].media_path).name == media.name


def test_batch_plan_rejects_missing_and_excessive_inputs(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="directory does not exist"):
        plan_directory_acquisition(tmp_path / "missing", language="fa")

    (tmp_path / "Show.S01E01.mkv").write_bytes(b"fixture")
    (tmp_path / "Show.S01E02.mkv").write_bytes(b"fixture")
    with pytest.raises(InvalidInputError, match="more than 1 media files"):
        plan_directory_acquisition(tmp_path, language="fa", maximum_media_files=1)


def test_batch_plan_rejects_a_file_output_directory(tmp_path: Path) -> None:
    output = tmp_path / "output.txt"
    output.write_text("fixture", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="not a directory"):
        plan_directory_acquisition(tmp_path, language="fa", output_directory=output)


def test_batch_plan_rejects_invalid_language_before_scanning(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="language tag"):
        plan_directory_acquisition(tmp_path, language="fa--IR")
