from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.transcription import select_audio_track
from lingomux.transcription.audio import build_audio_extraction_plan


def report(*streams: StreamInfo) -> MediaReport:
    return MediaReport(path="movie.mkv", format_name="matroska", streams=list(streams))


def test_audio_selection_matches_requested_language() -> None:
    selection = select_audio_track(
        report(
            StreamInfo(index=1, kind="audio", codec="aac", language="fas"),
            StreamInfo(
                index=2,
                kind="audio",
                codec="aac",
                language="eng",
                disposition={"default": 1},
            ),
        ),
        language="en",
    )

    assert selection.stream_index == 2
    assert "matches requested language en" in selection.reasons


def test_audio_selection_avoids_commentary() -> None:
    selection = select_audio_track(
        report(
            StreamInfo(
                index=1,
                kind="audio",
                codec="aac",
                language="eng",
                title="Director Commentary",
                disposition={"default": 1, "comment": 1},
            ),
            StreamInfo(index=2, kind="audio", codec="aac", language="eng", title="English"),
        ),
        language="en",
    )

    assert selection.stream_index == 2


def test_audio_selection_rejects_equally_suitable_tracks() -> None:
    with pytest.raises(
        InvalidInputError,
        match=r"Audio streams 2, 4 are equally suitable; pass --audio-track",
    ):
        select_audio_track(
            report(
                StreamInfo(index=4, kind="audio", codec="aac", language="eng"),
                StreamInfo(index=2, kind="audio", codec="aac", language="eng"),
                StreamInfo(index=6, kind="audio", codec="aac", language="fas"),
            ),
            language="en",
        )


def test_audio_selection_respects_an_explicit_stream() -> None:
    selection = select_audio_track(
        report(
            StreamInfo(index=1, kind="audio", codec="aac", language="eng"),
            StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng"),
        ),
        stream_index=1,
    )

    assert selection.stream_index == 1
    assert selection.score >= 1_000


def test_audio_selection_rejects_a_non_audio_override() -> None:
    with pytest.raises(InvalidInputError, match="not audio"):
        select_audio_track(
            report(StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng")),
            stream_index=2,
        )


def test_audio_selection_requires_a_requested_language_match() -> None:
    with pytest.raises(InvalidInputError, match="No audio stream matches"):
        select_audio_track(
            report(StreamInfo(index=1, kind="audio", codec="aac", language="jpn")),
            language="en",
        )


def test_audio_extraction_plan_is_deterministic() -> None:
    selection = select_audio_track(
        report(StreamInfo(index=3, kind="audio", codec="aac", language="eng")),
        stream_index=3,
    )

    plan = build_audio_extraction_plan(selection)

    assert plan.stream_index == 3
    assert plan.channels == 1
    assert plan.sample_rate_hz == 16_000
    assert plan.normalization == "none"
    assert plan.ffmpeg_arguments(Path("movie.mkv"), Path("audio.wav"))[-4:] == (
        "16000",
        "-c:a",
        "pcm_s16le",
        Path("audio.wav"),
    )


def test_transcription_package_exports_audio_plan() -> None:
    from lingomux import transcription

    assert transcription.build_audio_extraction_plan is build_audio_extraction_plan
    assert "AudioExtractionPlan" in transcription.__all__
