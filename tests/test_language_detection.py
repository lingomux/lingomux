import pytest
from pydantic import ValidationError

from lingomux.errors import TranscriptionError
from lingomux.transcription.evidence import SpeechBackend, TranscriptionEvidence
from lingomux.transcription.language_detection import (
    SpeechLanguageDecision,
    SpeechLanguagePolicy,
    SpeechLanguageSource,
    decide_speech_language,
)


def evidence_fixture(
    *,
    probability: float | None,
    override: str | None = None,
) -> TranscriptionEvidence:
    return TranscriptionEvidence(
        backend=SpeechBackend.FASTER_WHISPER,
        model="base.en",
        device="cpu",
        language="en",
        language_probability=probability,
        language_override=override,
        segments=(),
    )


def test_decide_speech_language_accepts_confident_detection() -> None:
    decision = decide_speech_language(evidence_fixture(probability=0.92))

    assert decision.language == "en"
    assert decision.source is SpeechLanguageSource.DETECTED
    assert decision.confidence == 0.92
    assert decision.minimum_confidence == 0.75
    assert decision.override is None


def test_decide_speech_language_blocks_low_confidence() -> None:
    with pytest.raises(TranscriptionError, match="60.0%.*75.0%"):
        decide_speech_language(evidence_fixture(probability=0.6))


def test_decide_speech_language_blocks_missing_confidence() -> None:
    with pytest.raises(TranscriptionError, match="did not return confidence"):
        decide_speech_language(evidence_fixture(probability=None))


def test_decide_speech_language_records_override_without_detection_claim() -> None:
    decision = decide_speech_language(
        evidence_fixture(probability=0.2, override="en-US"),
        policy=SpeechLanguagePolicy(minimum_confidence=0.95),
    )

    assert decision.source is SpeechLanguageSource.OVERRIDE
    assert decision.override == "en-US"
    assert decision.confidence is None
    assert decision.minimum_confidence == 0.95


def test_decide_speech_language_blocks_mismatched_override() -> None:
    evidence = evidence_fixture(probability=0.9, override="fa")

    with pytest.raises(TranscriptionError, match="returned en.*explicit fa"):
        decide_speech_language(evidence)


@pytest.mark.parametrize("value", [-0.1, 1.1, float("nan")])
def test_speech_language_policy_rejects_invalid_threshold(value: float) -> None:
    with pytest.raises(ValidationError):
        SpeechLanguagePolicy(minimum_confidence=value)


def test_speech_language_decision_rejects_false_override_evidence() -> None:
    with pytest.raises(ValidationError, match="cannot claim detection confidence"):
        SpeechLanguageDecision(
            language="en",
            source=SpeechLanguageSource.OVERRIDE,
            confidence=0.9,
            minimum_confidence=0.75,
            override="en-US",
        )


def test_transcription_package_exports_language_decision() -> None:
    from lingomux import transcription

    assert transcription.SpeechLanguageDecision is SpeechLanguageDecision
    assert transcription.SpeechLanguagePolicy is SpeechLanguagePolicy
    assert transcription.SpeechLanguageSource is SpeechLanguageSource
    assert transcription.decide_speech_language is decide_speech_language
    assert "SpeechLanguageDecision" in transcription.__all__
    assert "decide_speech_language" in transcription.__all__
