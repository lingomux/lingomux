from __future__ import annotations

import re
import unicodedata
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import sanitize_external_text
from lingomux.transcription.evidence import SegmentEvidence, TranscriptionEvidence

REPEATED_TEXT_SPACING = re.compile(r"\s+")


class AsrConfidenceIssueCode(StrEnum):
    VAD_DISABLED = "vad-disabled"
    NON_SPEECH_SPAN = "non-speech-span"
    NON_SPEECH_TRANSCRIPT = "non-speech-transcript"
    LOW_SEGMENT_CONFIDENCE = "low-segment-confidence"
    LOW_WORD_CONFIDENCE = "low-word-confidence"
    REPEATED_TEXT = "repeated-text"


class AsrConfidencePolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    minimum_word_confidence: float = Field(default=0.35, ge=0, le=1, allow_inf_nan=False)
    minimum_segment_confidence: float = Field(
        default=0.35,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    maximum_no_speech_probability: float = Field(
        default=0.6,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    minimum_non_speech_span_us: int = Field(default=2_000_000, gt=0)
    repeated_text_count: int = Field(default=3, ge=2, le=100)
    maximum_reported_issues: int = Field(default=200, ge=1, le=10_000)


class AsrConfidenceIssue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: AsrConfidenceIssueCode
    message: str = Field(min_length=1, max_length=1_000)
    cue_ids: tuple[str, ...] = ()
    start_us: int | None = Field(default=None, ge=0)
    end_us: int | None = Field(default=None, ge=0)
    observed_value: float | int | None = Field(default=None, allow_inf_nan=False)
    threshold: float | int | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_interval(self) -> AsrConfidenceIssue:
        if (self.start_us is None) != (self.end_us is None):
            raise ValueError("ASR confidence issue timing requires both boundaries")
        if self.start_us is not None and self.end_us is not None:
            if self.end_us <= self.start_us:
                raise ValueError("ASR confidence issue end must be after its start")
        return self


class AsrConfidenceReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    policy: AsrConfidencePolicy
    vad_enabled: bool | None
    segment_count: int = Field(ge=0)
    measured_segment_count: int = Field(ge=0)
    low_segment_count: int = Field(ge=0)
    word_count: int = Field(ge=0)
    measured_word_count: int = Field(ge=0)
    low_word_count: int = Field(ge=0)
    non_speech_transcript_count: int = Field(ge=0)
    non_speech_span_count: int = Field(ge=0)
    repeated_text_run_count: int = Field(ge=0)
    issue_count: int = Field(ge=0)
    issues_truncated: int = Field(ge=0)
    issues: tuple[AsrConfidenceIssue, ...] = ()

    @model_validator(mode="after")
    def validate_counts(self) -> AsrConfidenceReport:
        if self.measured_segment_count > self.segment_count:
            raise ValueError("measured segment count cannot exceed segment count")
        if self.low_segment_count > self.measured_segment_count:
            raise ValueError("low segment count cannot exceed measured segment count")
        if self.measured_word_count > self.word_count:
            raise ValueError("measured word count cannot exceed word count")
        if self.low_word_count > self.measured_word_count:
            raise ValueError("low word count cannot exceed measured word count")
        if self.issue_count != len(self.issues) + self.issues_truncated:
            raise ValueError("ASR confidence issue count does not match retained issues")
        return self


def evaluate_asr_confidence(
    evidence: TranscriptionEvidence,
    *,
    policy: AsrConfidencePolicy | None = None,
) -> AsrConfidenceReport:
    selected_policy = policy or AsrConfidencePolicy()
    configuration_issues: list[AsrConfidenceIssue] = []
    if evidence.vad_enabled is False:
        configuration_issues.append(
            AsrConfidenceIssue(
                code=AsrConfidenceIssueCode.VAD_DISABLED,
                message="Voice activity filtering was disabled for this transcription",
            )
        )

    measured_segments = 0
    low_segments = 0
    measured_words = 0
    low_words = 0
    non_speech_transcripts = 0
    confidence_issues: list[AsrConfidenceIssue] = []
    non_speech_transcript_issues: list[AsrConfidenceIssue] = []
    for segment in evidence.segments:
        if segment.confidence is not None:
            measured_segments += 1
            if segment.confidence < selected_policy.minimum_segment_confidence:
                low_segments += 1
                confidence_issues.append(_low_segment_issue(segment, selected_policy))
        if (
            segment.no_speech_probability is not None
            and segment.no_speech_probability > selected_policy.maximum_no_speech_probability
        ):
            non_speech_transcripts += 1
            non_speech_transcript_issues.append(
                _non_speech_transcript_issue(segment, selected_policy)
            )

        low_segment_words = [
            word
            for word in segment.words
            if word.confidence is not None
            and word.confidence < selected_policy.minimum_word_confidence
        ]
        measured_words += sum(word.confidence is not None for word in segment.words)
        low_words += len(low_segment_words)
        if low_segment_words:
            confidence_issues.append(
                AsrConfidenceIssue(
                    code=AsrConfidenceIssueCode.LOW_WORD_CONFIDENCE,
                    message=(
                        f"Cue {segment.cue_id} has {len(low_segment_words)} word confidence "
                        "values below the selected threshold"
                    ),
                    cue_ids=(segment.cue_id,),
                    start_us=segment.start_us,
                    end_us=segment.end_us,
                    observed_value=min(
                        word.confidence for word in low_segment_words if word.confidence is not None
                    ),
                    threshold=selected_policy.minimum_word_confidence,
                )
            )

    gaps = _non_speech_spans(evidence, selected_policy)
    repeated_runs = _repeated_text_issues(evidence.segments, selected_policy)
    issues = [
        *configuration_issues,
        *repeated_runs,
        *non_speech_transcript_issues,
        *confidence_issues,
        *gaps,
    ]
    retained = tuple(issues[: selected_policy.maximum_reported_issues])
    return AsrConfidenceReport(
        policy=selected_policy,
        vad_enabled=evidence.vad_enabled,
        segment_count=len(evidence.segments),
        measured_segment_count=measured_segments,
        low_segment_count=low_segments,
        word_count=len(evidence.words),
        measured_word_count=measured_words,
        low_word_count=low_words,
        non_speech_transcript_count=non_speech_transcripts,
        non_speech_span_count=len(gaps),
        repeated_text_run_count=len(repeated_runs),
        issue_count=len(issues),
        issues_truncated=len(issues) - len(retained),
        issues=retained,
    )


def _low_segment_issue(
    segment: SegmentEvidence,
    policy: AsrConfidencePolicy,
) -> AsrConfidenceIssue:
    return AsrConfidenceIssue(
        code=AsrConfidenceIssueCode.LOW_SEGMENT_CONFIDENCE,
        message=f"Cue {segment.cue_id} has low segment confidence",
        cue_ids=(segment.cue_id,),
        start_us=segment.start_us,
        end_us=segment.end_us,
        observed_value=segment.confidence,
        threshold=policy.minimum_segment_confidence,
    )


def _non_speech_transcript_issue(
    segment: SegmentEvidence,
    policy: AsrConfidencePolicy,
) -> AsrConfidenceIssue:
    return AsrConfidenceIssue(
        code=AsrConfidenceIssueCode.NON_SPEECH_TRANSCRIPT,
        message=(
            f"Cue {segment.cue_id} contains text where the model reported a high chance of "
            "silence, music, or other non-speech audio"
        ),
        cue_ids=(segment.cue_id,),
        start_us=segment.start_us,
        end_us=segment.end_us,
        observed_value=segment.no_speech_probability,
        threshold=policy.maximum_no_speech_probability,
    )


def _non_speech_spans(
    evidence: TranscriptionEvidence,
    policy: AsrConfidencePolicy,
) -> tuple[AsrConfidenceIssue, ...]:
    spans: list[AsrConfidenceIssue] = []
    cursor = 0
    for segment in evidence.segments:
        if segment.start_us - cursor >= policy.minimum_non_speech_span_us:
            spans.append(_non_speech_span_issue(cursor, segment.start_us, policy))
        cursor = max(cursor, segment.end_us)
    if (
        evidence.audio_duration_us is not None
        and evidence.audio_duration_us - cursor >= policy.minimum_non_speech_span_us
    ):
        spans.append(_non_speech_span_issue(cursor, evidence.audio_duration_us, policy))
    return tuple(spans)


def _non_speech_span_issue(
    start_us: int,
    end_us: int,
    policy: AsrConfidencePolicy,
) -> AsrConfidenceIssue:
    return AsrConfidenceIssue(
        code=AsrConfidenceIssueCode.NON_SPEECH_SPAN,
        message="No speech segment covers this span; it can contain silence or music",
        start_us=start_us,
        end_us=end_us,
        observed_value=end_us - start_us,
        threshold=policy.minimum_non_speech_span_us,
    )


def _repeated_text_issues(
    segments: tuple[SegmentEvidence, ...],
    policy: AsrConfidencePolicy,
) -> tuple[AsrConfidenceIssue, ...]:
    issues: list[AsrConfidenceIssue] = []
    run: list[SegmentEvidence] = []
    previous = ""
    for segment in segments:
        normalized = _normalized_repeated_text(segment.text)
        if normalized and normalized == previous:
            run.append(segment)
            continue
        if len(run) >= policy.repeated_text_count:
            issues.append(_repeated_text_issue(run, policy))
        run = [segment]
        previous = normalized
    if len(run) >= policy.repeated_text_count:
        issues.append(_repeated_text_issue(run, policy))
    return tuple(issues)


def _repeated_text_issue(
    segments: list[SegmentEvidence],
    policy: AsrConfidencePolicy,
) -> AsrConfidenceIssue:
    preview = sanitize_external_text(segments[0].text, limit=120) or "empty text"
    return AsrConfidenceIssue(
        code=AsrConfidenceIssueCode.REPEATED_TEXT,
        message=f"The same text repeats in {len(segments)} consecutive cues: {preview}",
        cue_ids=tuple(segment.cue_id for segment in segments[:100]),
        start_us=segments[0].start_us,
        end_us=segments[-1].end_us,
        observed_value=len(segments),
        threshold=policy.repeated_text_count,
    )


def _normalized_repeated_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    characters = [
        character
        for character in normalized
        if not unicodedata.category(character).startswith(("P", "S"))
    ]
    return REPEATED_TEXT_SPACING.sub(" ", "".join(characters)).strip()
