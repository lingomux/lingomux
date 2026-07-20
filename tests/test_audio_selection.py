import pytest

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.transcription import select_audio_track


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
