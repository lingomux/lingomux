from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lingomux.errors import TranscriptionError
from lingomux.languages import languages_match
from lingomux.transcription.evidence import TranscriptionEvidence


class SpeechLanguageSource(StrEnum):
    DETECTED = "detected"
    OVERRIDE = "override"


class SpeechLanguagePolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    minimum_confidence: float = Field(default=0.75, ge=0, le=1, allow_inf_nan=False)


class SpeechLanguageDecision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    language: str = Field(min_length=2, max_length=100)
    source: SpeechLanguageSource
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    minimum_confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    override: str | None = Field(default=None, min_length=2, max_length=100)

    @model_validator(mode="after")
    def validate_source(self) -> SpeechLanguageDecision:
        if self.source is SpeechLanguageSource.OVERRIDE:
            if self.override is None:
                raise ValueError("language override decision requires an override")
            if self.confidence is not None:
                raise ValueError("language override decision cannot claim detection confidence")
        elif self.override is not None:
            raise ValueError("detected language decision cannot contain an override")
        return self


def decide_speech_language(
    evidence: TranscriptionEvidence,
    *,
    policy: SpeechLanguagePolicy | None = None,
) -> SpeechLanguageDecision:
    selected_policy = policy or SpeechLanguagePolicy()
    if evidence.language_override is not None:
        if not languages_match(evidence.language, evidence.language_override):
            raise TranscriptionError(
                f"Speech engine returned {evidence.language} for the explicit "
                f"{evidence.language_override} language override"
            )
        return SpeechLanguageDecision(
            language=evidence.language,
            source=SpeechLanguageSource.OVERRIDE,
            minimum_confidence=selected_policy.minimum_confidence,
            override=evidence.language_override,
        )

    confidence = evidence.language_probability
    if confidence is None:
        raise TranscriptionError(
            "Speech language detection did not return confidence; pass --language to override it"
        )
    if confidence < selected_policy.minimum_confidence:
        raise TranscriptionError(
            f"Detected speech language confidence {confidence:.1%} is below the required "
            f"{selected_policy.minimum_confidence:.1%}; pass --language to override it"
        )
    return SpeechLanguageDecision(
        language=evidence.language,
        source=SpeechLanguageSource.DETECTED,
        confidence=confidence,
        minimum_confidence=selected_policy.minimum_confidence,
    )
