from pathlib import Path

import pytest

from lingomux.errors import TranscriptionError
from lingomux.transcription import parse_whisper_payload, read_whisper_json


def test_parse_whisper_payload_builds_timed_cues() -> None:
    document = parse_whisper_payload(
        {
            "language": "fas",
            "segments": [
                {"id": 9, "start": 0.1254, "end": 1.8756, "text": "  First line  "},
                {"id": 12, "start": 2.0, "end": 3.25, "text": "Second line"},
            ],
        }
    )

    assert document.language == "fa"
    assert [cue.id for cue in document.cues] == ["1", "2"]
    assert document.cues[0].start_us == 125_000
    assert document.cues[0].end_us == 1_876_000
    assert document.cues[0].text == "First line"


def test_parse_whisper_payload_accepts_a_language_override() -> None:
    document = parse_whisper_payload(
        {"language": "en", "segments": [{"start": 0, "end": 1, "text": "Text"}]},
        language="fa-IR",
    )

    assert document.language == "fa-IR"


@pytest.mark.parametrize(
    "segment",
    [
        {"start": -1, "end": 1, "text": "Text"},
        {"start": 1, "end": 1, "text": "Text"},
        {"start": 0, "end": float("inf"), "text": "Text"},
        {"start": 0, "end": 1, "text": "  "},
    ],
)
def test_parse_whisper_payload_rejects_invalid_segments(segment: object) -> None:
    with pytest.raises(TranscriptionError):
        parse_whisper_payload({"language": "en", "segments": [segment]})


def test_read_whisper_json_rejects_invalid_json(tmp_path: Path) -> None:
    output = tmp_path / "audio.json"
    output.write_text("not json", encoding="utf-8")

    with pytest.raises(TranscriptionError, match="Cannot read Whisper JSON"):
        read_whisper_json(output)
