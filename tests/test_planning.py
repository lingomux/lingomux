from pathlib import Path
from typing import cast

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.planning import plan_pipeline
from lingomux.subtitles import SubtitleSubtype


def report_with_subtitles(*streams: StreamInfo) -> MediaReport:
    return MediaReport(
        path=str(Path("film.mkv").resolve()),
        format_name="matroska",
        streams=[
            StreamInfo(index=0, kind="video", codec="h264"),
            StreamInfo(index=1, kind="audio", codec="aac", language="eng"),
            *streams,
        ],
    )


def test_plan_stops_when_target_track_exists(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas")
        )

    monkeypatch.setattr(
        "lingomux.planning.probe_media",
        fake_probe,
    )

    plan = plan_pipeline(Path("film.mkv"), target_language="fa")

    assert plan.already_present
    assert plan.output is None
    assert not plan.ready_to_run
    assert plan.steps[1].status == "planned"
    assert plan.steps[-1].status == "skipped"


def test_plan_steps_are_immutable(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles()

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa")

    assert isinstance(plan.steps, tuple)
    with pytest.raises(AttributeError):
        cast(list[object], plan.steps).append(plan.steps[0])


@pytest.mark.parametrize("codec", ["hdmv_pgs_subtitle", "dvd_subtitle"])
def test_plan_stops_when_a_bitmap_target_exists(
    codec: str,
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec=codec, language="fas")
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa")

    assert plan.already_present
    assert plan.source_kind == "embedded-target"
    assert plan.source_stream_index == 2
    assert codec in plan.steps[1].detail
    assert "bitmap images" in plan.steps[1].detail
    assert plan.steps[-1].status == "skipped"


def test_plan_selects_requested_source_language(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="deu"),
            StreamInfo(index=3, kind="subtitle", codec="ass", language="eng"),
        )

    monkeypatch.setattr(
        "lingomux.planning.probe_media",
        fake_probe,
    )

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert plan.source_stream_index == 3
    assert plan.source_language == "en"
    assert plan.ready_to_run
    assert not any(step.encodes_media for step in plan.steps)


def test_plan_reports_available_transcription_stage(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles()

    monkeypatch.setattr(
        "lingomux.planning.probe_media",
        fake_probe,
    )

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert not plan.ready_to_run
    assert plan.source_kind == "speech-recognition"
    assert plan.steps[1].status == "ready"
    assert "installed Whisper" in plan.steps[1].detail


def test_plan_does_not_treat_conflicting_scripts_as_the_target(
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="zh-Hans"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="zh-Hant", source_language="en")

    assert not plan.already_present
    assert plan.source_stream_index == 3


def test_plan_does_not_match_conflicting_source_regions(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="pt-BR"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="pt-PT")

    assert plan.source_kind == "speech-recognition"
    assert plan.source_stream_index is None


def test_plan_accepts_an_unspecified_base_language_track(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="zh"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="zh-Hant")

    assert plan.already_present
    assert plan.source_stream_index == 2


@pytest.mark.parametrize(
    ("container_language", "requested_language"),
    [("deu", "de"), ("fra", "fr"), ("spa", "es"), ("zho", "zh")],
)
def test_plan_matches_common_container_language_codes(
    container_language: str,
    requested_language: str,
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language=container_language,
            ),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(
        Path("film.mkv"),
        target_language="fa",
        source_language=requested_language,
    )

    assert plan.source_kind == "embedded-text"
    assert plan.source_stream_index == 2
    assert plan.source_language == requested_language


def test_plan_blocks_mov_text_stream_copy_to_matroska(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(Path("film.mp4").resolve()),
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
            streams=[
                StreamInfo(index=0, kind="video", codec="h264"),
                StreamInfo(index=1, kind="audio", codec="aac", language="eng"),
                StreamInfo(index=2, kind="subtitle", codec="mov_text", language="eng"),
            ],
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mp4"), target_language="fa", source_language="en")

    assert plan.source_kind == "embedded-text"
    assert not plan.ready_to_run
    assert "mov_text" in plan.steps[-2].detail
    assert plan.steps[-2].status == "planned"


def test_plan_uses_an_explicit_untagged_source_track(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="und"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="deu"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(
        Path("film.mkv"),
        target_language="fa",
        source_language="en",
        source_stream_index=2,
    )

    assert plan.ready_to_run
    assert plan.source_stream_index == 2
    assert plan.source_language == "en"


def test_plan_rejects_an_explicit_audio_source_track(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles()

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    with pytest.raises(InvalidInputError, match="not a subtitle"):
        plan_pipeline(
            Path("film.mkv"),
            target_language="fa",
            source_language="en",
            source_stream_index=1,
        )


def test_plan_does_not_treat_forced_subtitles_as_full_target(
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language="fas",
                title="Persian Forced",
                disposition={"forced": 1},
            ),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert not plan.already_present
    assert plan.source_stream_index == 3
    assert plan.target_subtype is SubtitleSubtype.FULL_DIALOGUE


def test_plan_prefers_full_dialogue_over_default_forced_source(
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language="eng",
                title="English Forced",
                disposition={"default": 1, "forced": 1},
            ),
            StreamInfo(
                index=3,
                kind="subtitle",
                codec="subrip",
                language="eng",
                title="English",
            ),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert plan.source_stream_index == 3
    assert plan.source_subtype is SubtitleSubtype.FULL_DIALOGUE


def test_plan_can_request_an_existing_sdh_target(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language="fas",
                title="Persian SDH",
                disposition={"hearing_impaired": 1},
            ),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(
        Path("film.mkv"),
        target_language="fa",
        target_subtype=SubtitleSubtype.SDH,
    )

    assert plan.already_present
    assert plan.source_subtype is SubtitleSubtype.SDH


def test_plan_rejects_an_ambiguous_source_tie(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    with pytest.raises(InvalidInputError, match="ambiguous between streams 2, 3"):
        plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")


def test_plan_uses_an_explicit_track_to_resolve_a_tie(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(
        Path("film.mkv"),
        target_language="fa",
        source_language="en",
        source_stream_index=3,
    )

    assert plan.source_stream_index == 3


def test_plan_prefers_an_exact_regional_source_language(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="en"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="en-GB"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en-GB")

    assert plan.source_stream_index == 3


def test_plan_prefers_a_named_full_dialogue_source(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng"),
            StreamInfo(
                index=3,
                kind="subtitle",
                codec="subrip",
                language="eng",
                title="English Full Dialogue",
            ),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert plan.source_stream_index == 3


def test_plan_prefers_a_known_language_without_an_override(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="und"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa")

    assert plan.source_stream_index == 3


def test_plan_prefers_a_default_source(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng"),
            StreamInfo(
                index=3,
                kind="subtitle",
                codec="subrip",
                language="eng",
                disposition={"default": 1},
            ),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert plan.source_stream_index == 3


def test_plan_prefers_a_higher_scored_text_codec(monkeypatch: MonkeyPatch) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report_with_subtitles(
            StreamInfo(index=2, kind="subtitle", codec="mov_text", language="eng"),
            StreamInfo(index=3, kind="subtitle", codec="subrip", language="eng"),
        )

    monkeypatch.setattr("lingomux.planning.probe_media", fake_probe)

    plan = plan_pipeline(Path("film.mkv"), target_language="fa", source_language="en")

    assert plan.source_stream_index == 3
