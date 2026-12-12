import pytest
from pydantic import ValidationError

from lingomux.transcription.confidence import (
    AsrConfidenceIssue,
    AsrConfidenceIssueCode,
    AsrConfidencePolicy,
    AsrConfidenceReport,
    evaluate_asr_confidence,
)
from lingomux.transcription.evidence import (
    SegmentEvidence,
    SpeechBackend,
    TranscriptionEvidence,
    WordTiming,
    WordTimingStatus,
)


def evidence_fixture() -> TranscriptionEvidence:
    repeated = (
        SegmentEvidence(cue_id="2", start_us=4_000_000, end_us=5_000_000, text="Music now!"),
        SegmentEvidence(cue_id="3", start_us=5_000_000, end_us=6_000_000, text="music now"),
        SegmentEvidence(cue_id="4", start_us=6_000_000, end_us=7_000_000, text="MUSIC NOW."),
    )
    return TranscriptionEvidence(
        backend=SpeechBackend.FASTER_WHISPER,
        model="base.en",
        device="cpu",
        compute_type="int8",
        language="en",
        vad_enabled=False,
        audio_duration_us=12_000_000,
        vad_speech_duration_us=4_000_000,
        segments=(
            SegmentEvidence(
                cue_id="1",
                start_us=2_000_000,
                end_us=3_000_000,
                text="Uncertain words",
                confidence=0.2,
                no_speech_probability=0.8,
                words=(
                    WordTiming(
                        text="Uncertain",
                        start_us=2_000_000,
                        end_us=2_400_000,
                        confidence=0.1,
                        status=WordTimingStatus.ALIGNED,
                    ),
                    WordTiming(
                        text="words",
                        start_us=2_500_000,
                        end_us=3_000_000,
                        confidence=0.9,
                        status=WordTimingStatus.ALIGNED,
                    ),
                ),
            ),
            *repeated,
        ),
    )


def test_evaluate_asr_confidence_reports_each_policy_signal() -> None:
    report = evaluate_asr_confidence(evidence_fixture())

    assert report.segment_count == 4
    assert report.measured_segment_count == 1
    assert report.low_segment_count == 1
    assert report.word_count == 2
    assert report.measured_word_count == 2
    assert report.low_word_count == 1
    assert report.non_speech_transcript_count == 1
    assert report.non_speech_span_count == 2
    assert report.repeated_text_run_count == 1
    assert report.issue_count == 7
    assert report.issues_truncated == 0
    assert {issue.code for issue in report.issues} == {
        AsrConfidenceIssueCode.VAD_DISABLED,
        AsrConfidenceIssueCode.NON_SPEECH_SPAN,
        AsrConfidenceIssueCode.NON_SPEECH_TRANSCRIPT,
        AsrConfidenceIssueCode.LOW_SEGMENT_CONFIDENCE,
        AsrConfidenceIssueCode.LOW_WORD_CONFIDENCE,
        AsrConfidenceIssueCode.REPEATED_TEXT,
    }

    repeated = next(
        issue for issue in report.issues if issue.code is AsrConfidenceIssueCode.REPEATED_TEXT
    )
    assert repeated.cue_ids == ("2", "3", "4")
    assert repeated.observed_value == 3


def test_evaluate_asr_confidence_uses_selected_thresholds() -> None:
    policy = AsrConfidencePolicy(
        minimum_word_confidence=0.05,
        minimum_segment_confidence=0.1,
        maximum_no_speech_probability=0.9,
        minimum_non_speech_span_us=6_000_000,
        repeated_text_count=4,
    )

    report = evaluate_asr_confidence(evidence_fixture(), policy=policy)

    assert report.low_segment_count == 0
    assert report.low_word_count == 0
    assert report.non_speech_transcript_count == 0
    assert report.non_speech_span_count == 0
    assert report.repeated_text_run_count == 0
    assert [issue.code for issue in report.issues] == [AsrConfidenceIssueCode.VAD_DISABLED]


def test_evaluate_asr_confidence_bounds_issue_details() -> None:
    policy = AsrConfidencePolicy(maximum_reported_issues=2)

    report = evaluate_asr_confidence(evidence_fixture(), policy=policy)

    assert report.issue_count == 7
    assert len(report.issues) == 2
    assert report.issues_truncated == 5


def test_evaluate_asr_confidence_ignores_missing_scores() -> None:
    evidence = TranscriptionEvidence(
        backend=SpeechBackend.WHISPERX,
        model="large-v3",
        device="cpu",
        language="fa",
        vad_enabled=True,
        segments=(
            SegmentEvidence(
                cue_id="1",
                start_us=0,
                end_us=1_000_000,
                text="متن",
                words=(WordTiming(text="متن", status=WordTimingStatus.UNKNOWN),),
            ),
        ),
    )

    report = evaluate_asr_confidence(evidence)

    assert report.issue_count == 0
    assert report.measured_segment_count == 0
    assert report.measured_word_count == 0


@pytest.mark.parametrize(
    "values",
    [
        {"minimum_word_confidence": -0.1},
        {"minimum_segment_confidence": 1.1},
        {"maximum_no_speech_probability": float("nan")},
        {"minimum_non_speech_span_us": 0},
        {"repeated_text_count": 1},
        {"maximum_reported_issues": 0},
    ],
)
def test_asr_confidence_policy_rejects_invalid_thresholds(
    values: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        AsrConfidencePolicy.model_validate(values)


def test_asr_confidence_issue_requires_complete_interval() -> None:
    with pytest.raises(ValidationError, match="requires both boundaries"):
        AsrConfidenceIssue(
            code=AsrConfidenceIssueCode.NON_SPEECH_SPAN,
            message="missing end",
            start_us=0,
        )


def test_asr_confidence_report_rejects_inconsistent_counts() -> None:
    with pytest.raises(ValidationError, match="issue count"):
        AsrConfidenceReport(
            policy=AsrConfidencePolicy(),
            vad_enabled=True,
            segment_count=0,
            measured_segment_count=0,
            low_segment_count=0,
            word_count=0,
            measured_word_count=0,
            low_word_count=0,
            non_speech_transcript_count=0,
            non_speech_span_count=0,
            repeated_text_run_count=0,
            issue_count=1,
            issues_truncated=0,
        )


def test_transcription_package_exports_confidence_policy() -> None:
    from lingomux import transcription

    assert transcription.AsrConfidenceIssue is AsrConfidenceIssue
    assert transcription.AsrConfidenceIssueCode is AsrConfidenceIssueCode
    assert transcription.AsrConfidencePolicy is AsrConfidencePolicy
    assert transcription.AsrConfidenceReport is AsrConfidenceReport
    assert transcription.evaluate_asr_confidence is evaluate_asr_confidence
    assert "AsrConfidencePolicy" in transcription.__all__
    assert "evaluate_asr_confidence" in transcription.__all__
