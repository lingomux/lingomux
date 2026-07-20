from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.media.track_validation import validate_subtitle_track


def _report(media: Path, stream: StreamInfo) -> MediaReport:
    return MediaReport(path=str(media.resolve()), format_name="matroska", streams=[stream])


def _use_report(monkeypatch: MonkeyPatch, report: MediaReport) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report

    monkeypatch.setattr("lingomux.media.track_validation.probe_media", fake_probe)


def _write_extracted(
    _media: Path,
    *,
    stream_index: int,
    output: Path,
) -> Path:
    assert stream_index == 2
    output.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nA readable subtitle.\n",
        encoding="utf-8",
    )
    return output


def test_validate_subtitle_track_returns_a_typed_report(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    stream = StreamInfo(
        index=2,
        kind="subtitle",
        codec="subrip",
        language="eng",
        title="English Full",
    )
    _use_report(monkeypatch, _report(media, stream))
    monkeypatch.setattr("lingomux.media.track_validation.extract_subtitle", _write_extracted)

    report = validate_subtitle_track(media, stream_index=2)

    assert report.passed
    assert report.language == "en"
    assert report.subtype.value == "full"
    assert report.lint.cue_count == 1
    assert report.model_dump(mode="json")["passed"] is True


def test_validate_subtitle_track_strict_mode_rejects_warnings(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    stream = StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng")
    _use_report(monkeypatch, _report(media, stream))

    def write_short(_media: Path, *, stream_index: int, output: Path) -> Path:
        assert stream_index == 2
        output.write_text(
            "1\n00:00:00,000 --> 00:00:00,100\nShort.\n",
            encoding="utf-8",
        )
        return output

    monkeypatch.setattr("lingomux.media.track_validation.extract_subtitle", write_short)

    report = validate_subtitle_track(media, stream_index=2, strict=True)

    assert not report.passed
    assert report.lint.error_count == 0
    assert report.lint.warning_count > 0


@pytest.mark.parametrize(
    ("stream", "message"),
    [
        (StreamInfo(index=1, kind="audio", codec="aac"), "not a subtitle"),
        (
            StreamInfo(index=2, kind="subtitle", codec="hdmv_pgs_subtitle"),
            "requires an OCR workflow",
        ),
    ],
)
def test_validate_subtitle_track_rejects_unsupported_streams(
    stream: StreamInfo,
    message: str,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    _use_report(monkeypatch, _report(media, stream))

    with pytest.raises(InvalidInputError, match=message):
        validate_subtitle_track(media, stream_index=stream.index)


def test_validate_subtitle_track_rejects_a_missing_stream(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    _use_report(
        monkeypatch,
        _report(media, StreamInfo(index=2, kind="subtitle", codec="subrip")),
    )

    with pytest.raises(InvalidInputError, match="Stream 9 does not exist"):
        validate_subtitle_track(media, stream_index=9)


def test_validate_subtitle_track_accepts_a_language_override(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    stream = StreamInfo(index=2, kind="subtitle", codec="subrip", language="und")
    _use_report(monkeypatch, _report(media, stream))
    monkeypatch.setattr("lingomux.media.track_validation.extract_subtitle", _write_extracted)

    report = validate_subtitle_track(media, stream_index=2, language="en-US")

    assert report.language == "en-US"
