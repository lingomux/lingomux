import pytest
from pydantic import ValidationError

from lingomux.transcription.evidence import (
    SegmentEvidence,
    SpeechBackend,
    TranscriptionEvidence,
    WordTiming,
    WordTimingStatus,
)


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
    assert transcription.SpeechBackend is SpeechBackend
    assert transcription.TranscriptionEvidence is TranscriptionEvidence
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


def test_transcription_evidence_reports_word_coverage() -> None:
    evidence = TranscriptionEvidence(
        backend=SpeechBackend.FASTER_WHISPER,
        model="base.en",
        device="cuda",
        compute_type="float16",
        language="en",
        language_probability=0.98,
        segments=(
            SegmentEvidence(
                cue_id="1",
                start_us=0,
                end_us=1_000_000,
                text="Hello there",
                words=(
                    WordTiming(
                        text="Hello",
                        start_us=0,
                        end_us=400_000,
                        status=WordTimingStatus.ALIGNED,
                    ),
                    WordTiming(text="there", status=WordTimingStatus.UNKNOWN),
                ),
            ),
        ),
    )

    assert evidence.timed_word_coverage == 0.5
    assert [word.text for word in evidence.words] == ["Hello", "there"]


def test_transcription_evidence_rejects_duplicate_cues() -> None:
    segment = SegmentEvidence(cue_id="1", start_us=0, end_us=1, text="One")
    with pytest.raises(ValidationError, match="cue IDs must be unique"):
        TranscriptionEvidence(
            backend=SpeechBackend.WHISPERX,
            model="large-v3",
            device="cpu",
            language="en",
            segments=(segment, segment),
        )
