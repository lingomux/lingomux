import pytest
from pydantic import ValidationError

from lingomux.transcription.evidence import WordTiming, WordTimingStatus


def test_word_timing_accepts_aligned_evidence() -> None:
    word = WordTiming(
        text="  Hello ",
        start_us=100_000,
        end_us=450_000,
        confidence=0.93,
        status=WordTimingStatus.ALIGNED,
        speaker=" narrator ",
    )

    assert word.text == "Hello"
    assert word.speaker == "narrator"
    assert word.status == "aligned"


def test_transcription_package_exports_word_evidence() -> None:
    from lingomux import transcription

    assert transcription.WordTiming is WordTiming
    assert transcription.WordTimingStatus is WordTimingStatus
    assert "WordTiming" in transcription.__all__
    assert "WordTimingStatus" in transcription.__all__


@pytest.mark.parametrize(
    "values",
    [
        {"text": " ", "status": "unknown"},
        {"text": "bad\ntext", "status": "unknown"},
        {"text": "word", "start_us": 0, "status": "aligned"},
        {"text": "word", "start_us": 2, "end_us": 1, "status": "aligned"},
        {"text": "word", "status": "aligned"},
        {"text": "word", "start_us": 1, "end_us": 2, "status": "unknown"},
        {"text": "word", "status": "unknown", "speaker": " "},
    ],
)
def test_word_timing_rejects_false_evidence(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        WordTiming.model_validate(values)
