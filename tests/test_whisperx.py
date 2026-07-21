import pytest

from lingomux.errors import TranscriptionError
from lingomux.transcription.whisperx import parse_whisperx_payload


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
