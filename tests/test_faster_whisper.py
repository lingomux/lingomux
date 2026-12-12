from pathlib import Path

import pytest

from lingomux.errors import TranscriptionError
from lingomux.transcription.faster_whisper import (
    parse_faster_whisper_payload,
    read_faster_whisper_json,
)


def test_parse_faster_whisper_builds_cues_and_words() -> None:
    result = parse_faster_whisper_payload(
        {
            "model": "base.en",
            "model_revision": "revision-1",
            "device": "cuda",
            "compute_type": "float16",
            "language": "eng",
            "language_probability": 0.97,
            "language_override": "en-US",
            "vad_filter": True,
            "audio_duration": 2.0,
            "vad_speech_duration": 1.75,
            "segments": [
                {
                    "start": 0.1254,
                    "end": 1.8756,
                    "text": " Hello world ",
                    "avg_logprob": -0.1,
                    "no_speech_probability": 0.02,
                    "words": [
                        {"word": " Hello", "start": 0.1254, "end": 0.75, "probability": 0.9},
                        {"word": "world", "start": 0.8, "end": 1.8756, "probability": 0.8},
                    ],
                }
            ],
        }
    )

    assert result.document.language == "en"
    assert result.document.cues[0].start_us == 125_000
    assert result.document.cues[0].end_us == 1_876_000
    assert result.document.cues[0].text == "Hello world"
    assert result.evidence.backend == "faster-whisper"
    assert result.evidence.model_revision == "revision-1"
    assert result.evidence.language_override == "en-US"
    assert result.evidence.vad_enabled is True
    assert result.evidence.audio_duration_us == 2_000_000
    assert result.evidence.vad_speech_duration_us == 1_750_000
    assert result.evidence.segments[0].no_speech_probability == 0.02
    assert result.evidence.timed_word_coverage == 1.0
    assert [word.text for word in result.evidence.words] == ["Hello", "world"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {
            "model": "base.en",
            "device": "cpu",
            "language": "en",
            "segments": [{"start": 1, "end": 1, "text": "bad"}],
        },
    ],
)
def test_parse_faster_whisper_rejects_invalid_payload(payload: object) -> None:
    with pytest.raises(TranscriptionError):
        parse_faster_whisper_payload(payload)


def test_read_faster_whisper_json_rejects_invalid_json(tmp_path: Path) -> None:
    output = tmp_path / "result.json"
    output.write_text("not json", encoding="utf-8")

    with pytest.raises(TranscriptionError, match="Cannot read faster-whisper JSON"):
        read_faster_whisper_json(output)


def test_read_faster_whisper_json_enforces_size_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "result.json"
    output.write_bytes(b"x" * 11)
    monkeypatch.setattr(
        "lingomux.transcription.faster_whisper.MAXIMUM_FASTER_WHISPER_JSON_BYTES", 10
    )

    with pytest.raises(TranscriptionError, match="100 MB"):
        read_faster_whisper_json(output)
