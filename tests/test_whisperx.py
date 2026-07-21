from pathlib import Path

import pytest

from lingomux.errors import TranscriptionError
from lingomux.transcription.whisperx import (
    parse_whisperx_payload,
    read_whisperx_cli_json,
    read_whisperx_json,
)


def test_parse_whisperx_preserves_alignment_evidence() -> None:
    result = parse_whisperx_payload(
        {
            "model": "large-v3",
            "alignment_model": "WAV2VEC2_ASR_BASE_960H",
            "device": "cuda",
            "compute_type": "float16",
            "language": "eng",
            "segments": [
                {
                    "start": 0.0,
                    "end": 1.0,
                    "text": "Hello world",
                    "words": [
                        {"word": "Hello", "start": 0.0, "end": 0.4, "score": 0.93},
                        {
                            "word": "world",
                            "start": 0.5,
                            "end": 1.0,
                            "score": 0.89,
                            "speaker": "SPEAKER_00",
                        },
                    ],
                }
            ],
        }
    )

    assert result.document.language == "en"
    assert result.evidence.backend == "whisperx"
    assert result.evidence.timed_word_coverage == 1.0
    assert result.evidence.words[1].speaker == "SPEAKER_00"
    assert result.alignment_model == "WAV2VEC2_ASR_BASE_960H"


def test_parse_whisperx_marks_unaligned_words_unknown() -> None:
    result = parse_whisperx_payload(
        {
            "model": "large-v3",
            "device": "cpu",
            "language": "fa",
            "segments": [
                {
                    "start": 0,
                    "end": 1,
                    "text": "متن",
                    "words": [{"word": "متن"}],
                }
            ],
        }
    )

    assert result.evidence.timed_word_coverage == 0
    assert result.evidence.words[0].status == "unknown"


def test_parse_whisperx_rejects_invalid_intervals() -> None:
    with pytest.raises(TranscriptionError):
        parse_whisperx_payload(
            {
                "model": "large-v3",
                "device": "cpu",
                "language": "en",
                "segments": [{"start": 1, "end": 1, "text": "bad"}],
            }
        )


def test_read_whisperx_json_rejects_invalid_data(tmp_path: Path) -> None:
    output = tmp_path / "alignment.json"
    output.write_text("not json", encoding="utf-8")

    with pytest.raises(TranscriptionError, match="Cannot read WhisperX JSON"):
        read_whisperx_json(output)


def test_read_whisperx_json_enforces_size_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "alignment.json"
    output.write_bytes(b"x" * 11)
    monkeypatch.setattr("lingomux.transcription.whisperx.MAXIMUM_WHISPERX_JSON_BYTES", 10)

    with pytest.raises(TranscriptionError, match="100 MB"):
        read_whisperx_json(output)


def test_read_whisperx_cli_json_adds_invocation_metadata(tmp_path: Path) -> None:
    output = tmp_path / "audio.json"
    output.write_text(
        '{"language":"en","segments":[{"start":0,"end":1,"text":"Hello"}]}',
        encoding="utf-8",
    )

    result = read_whisperx_cli_json(
        output,
        model="large-v3",
        model_revision="revision-1",
        alignment_model="WAV2VEC2_ASR_BASE_960H",
        device="cuda",
        compute_type="float16",
    )

    assert result.evidence.model == "large-v3"
    assert result.evidence.model_revision == "revision-1"
    assert result.alignment_model == "WAV2VEC2_ASR_BASE_960H"
