import pytest

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.ocr import bitmap_subtitle_streams, select_bitmap_subtitle_stream


def report(*streams: StreamInfo) -> MediaReport:
    return MediaReport(path="film.mkv", format_name="matroska", streams=list(streams))


def test_bitmap_selection_ignores_text_subtitles() -> None:
    text = StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng")
    pgs = StreamInfo(index=3, kind="subtitle", codec="hdmv_pgs_subtitle", language="fas")

    assert bitmap_subtitle_streams(report(text, pgs)) == (pgs,)
    assert select_bitmap_subtitle_stream(report(text, pgs), language="fa") == pgs


def test_bitmap_selection_prefers_default_track() -> None:
    first = StreamInfo(index=2, kind="subtitle", codec="dvd_subtitle", language="eng")
    default = StreamInfo(
        index=3,
        kind="subtitle",
        codec="dvb_subtitle",
        language="eng",
        disposition={"default": 1},
    )

    assert select_bitmap_subtitle_stream(report(first, default)) == default


def test_bitmap_selection_reports_ambiguity() -> None:
    streams = report(
        StreamInfo(index=2, kind="subtitle", codec="dvd_subtitle"),
        StreamInfo(index=3, kind="subtitle", codec="xsub"),
    )

    with pytest.raises(InvalidInputError, match="2, 3"):
        select_bitmap_subtitle_stream(streams)
