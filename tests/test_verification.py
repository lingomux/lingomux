from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.media.models import MediaReport, StreamInfo
from lingomux.media.verify import verify_muxed_media


def report(path: str, *streams: StreamInfo) -> MediaReport:
    return MediaReport(path=path, format_name="matroska", streams=list(streams))


def use_reports(
    monkeypatch: MonkeyPatch,
    source: MediaReport,
    output: MediaReport,
) -> None:
    def fake_probe(path: Path) -> MediaReport:
        return source if path.name == "source.mkv" else output

    monkeypatch.setattr("lingomux.media.verify.probe_media", fake_probe)


def test_hashing_reports_a_missing_output_stream(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
    )
    use_reports(monkeypatch, source, output)

    def fake_hash(_path: Path, _index: int) -> str:
        return "hash"

    monkeypatch.setattr("lingomux.media.verify.stream_hash", fake_hash)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in result.issues}
    assert "stream-count" in codes
    assert "stream-hash-unavailable" in codes
    assert result.media_hashes_checked == 1


def test_verification_rejects_an_extra_output_stream(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=2, kind="data", codec="bin_data"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert "stream-count" in {issue.code for issue in result.issues}


def test_verification_requires_the_appended_track_to_match(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Wrong"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.subtitle_stream_index is None
    assert "subtitle-metadata" in {issue.code for issue in result.issues}


def test_hashing_uses_the_matching_output_position(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=3, kind="audio", codec="aac"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=4, kind="audio", codec="aac"),
        StreamInfo(index=5, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)
    calls: list[tuple[str, int]] = []

    def fake_hash(path: Path, index: int) -> str:
        calls.append((path.name, index))
        return "same"

    monkeypatch.setattr("lingomux.media.verify.stream_hash", fake_hash)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    assert result.passed
    assert calls == [
        ("source.mkv", 0),
        ("output.mkv", 0),
        ("source.mkv", 3),
        ("output.mkv", 4),
    ]


def test_verification_maps_streams_around_an_attachment(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=3, kind="attachment", codec="ttf", title="font.ttf"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=3, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=4, kind="attachment", codec="ttf", title="font.ttf"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed
    assert result.subtitle_stream_index == 3


@pytest.mark.parametrize(
    ("default", "forced"),
    [(False, False), (True, False), (False, True), (True, True)],
)
def test_verification_checks_new_subtitle_dispositions(
    monkeypatch: MonkeyPatch,
    default: bool,
    forced: bool,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            language="fas",
            title="Persian",
            disposition={"default": int(default), "forced": int(forced)},
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        default=default,
        forced=forced,
    )

    assert result.passed
    assert result.subtitle_is_default is default
    assert result.subtitle_is_forced is forced


def test_verification_rejects_wrong_new_subtitle_disposition(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            language="fas",
            title="Persian",
            disposition={"forced": 1},
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert not result.passed
    assert "subtitle-disposition" in {issue.code for issue in result.issues}
