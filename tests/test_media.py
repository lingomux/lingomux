import json
from pathlib import Path
from typing import Any, cast

from lingomux.media.ffprobe import parse_probe_document


def test_parse_probe_document() -> None:
    fixture = Path(__file__).parent / "fixtures" / "ffprobe.json"
    payload = cast(dict[str, Any], json.loads(fixture.read_text(encoding="utf-8")))

    report = parse_probe_document(Path("sample.mkv"), payload)

    assert report.format_name == "matroska,webm"
    assert report.duration_seconds == 30.0
    assert report.size_bytes == 1_000_000
    assert len(report.streams) == 3
    assert report.streams[0].frame_rate == "24000/1001"
    assert report.streams[0].is_default
    assert report.streams[2].language == "fas"
    assert report.chapters[0].title == "Opening"


def test_streams_of_type() -> None:
    fixture = Path(__file__).parent / "fixtures" / "ffprobe.json"
    payload = cast(dict[str, Any], json.loads(fixture.read_text(encoding="utf-8")))

    report = parse_probe_document(Path("sample.mkv"), payload)

    assert [stream.index for stream in report.streams_of_type("subtitle")] == [2]
