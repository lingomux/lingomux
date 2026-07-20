import pytest
from pydantic import ValidationError

from lingomux.transcription.evidence import SegmentEvidence, WordTiming, WordTimingStatus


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
    assert transcription.SegmentEvidence is SegmentEvidence
    assert "SegmentEvidence" in transcription.__all__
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


def test_segment_evidence_contains_timed_words() -> None:
    segment = SegmentEvidence(
        cue_id="cue-1",
        start_us=1_000_000,
        end_us=2_000_000,
        text="Hello there",
        words=(
            WordTiming(
                text="Hello",
                start_us=1_000_000,
                end_us=1_400_000,
                status=WordTimingStatus.ALIGNED,
            ),
        ),
    )

    assert segment.words[0].text == "Hello"


def test_segment_evidence_rejects_words_outside_interval() -> None:
    with pytest.raises(ValidationError, match="inside their segment"):
        SegmentEvidence(
            cue_id="cue-1",
            start_us=1_000_000,
            end_us=2_000_000,
            text="Hello",
            words=(
                WordTiming(
                    text="Hello",
                    start_us=900_000,
                    end_us=1_400_000,
                    status=WordTimingStatus.ALIGNED,
                ),
            ),
        )
