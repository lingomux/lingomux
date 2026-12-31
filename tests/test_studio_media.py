from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.studio import StudioSubtitleKind, StudioWorkspace, inspect_workspace_media


def test_studio_media_inspection_classifies_real_track_uses(tmp_path: Path) -> None:
    media = tmp_path / "episode.mkv"
    media.write_bytes(b"media")
    report = MediaReport(
        path=str(media),
        format_name="matroska,webm",
        format_long_name="Matroska / WebM",
        duration_seconds=2_703.5,
        streams=[
            StreamInfo(
                index=0,
                kind="video",
                codec="h264",
                width=1280,
                height=720,
                disposition={"default": 1},
            ),
            StreamInfo(
                index=1,
                kind="audio",
                codec="eac3",
                language="fa",
                title="Persian dub",
                channels=6,
                channel_layout="5.1(side)",
            ),
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language="eng",
                title="English SDH",
            ),
            StreamInfo(
                index=3,
                kind="subtitle",
                codec="hdmv_pgs_subtitle",
                language="kor",
                title="Korean signs\u202e",
                disposition={"forced": 1},
            ),
        ],
    )
    seen: list[Path] = []

    def probe(path: Path) -> MediaReport:
        seen.append(path)
        return report

    inspection = inspect_workspace_media(
        StudioWorkspace(tmp_path),
        "episode.mkv",
        probe=probe,
    )

    assert seen == [media.resolve()]
    assert inspection.path == "episode.mkv"
    assert inspection.format_name == "Matroska / WebM"
    assert inspection.duration_seconds == 2_703.5
    assert [stream.subtitle_kind for stream in inspection.streams] == [
        None,
        None,
        StudioSubtitleKind.TEXT,
        StudioSubtitleKind.BITMAP,
    ]
    assert inspection.streams[0].is_default is True
    assert inspection.streams[1].channels == 6
    assert inspection.streams[3].title == "Korean signs"
    assert str(tmp_path) not in inspection.model_dump_json()


@pytest.mark.parametrize("value", ["", "missing.mkv", "."])
def test_studio_media_inspection_rejects_unusable_paths(tmp_path: Path, value: str) -> None:
    with pytest.raises(InvalidInputError):
        inspect_workspace_media(StudioWorkspace(tmp_path), value)


def test_studio_media_inspection_rejects_paths_outside_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"media")

    with pytest.raises(InvalidInputError, match="outside"):
        inspect_workspace_media(StudioWorkspace(workspace), str(outside))
