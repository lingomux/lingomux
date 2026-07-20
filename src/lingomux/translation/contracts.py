from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class TranslationText(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cue_id: str
    text: str


class TranslationBatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_language: str
    target_language: str
    dialogue_register: str = "natural dialogue"
    glossary: dict[str, str] = Field(default_factory=dict)
    context_before: list[TranslationText] = []
    cues: list[TranslationText]
    context_after: list[TranslationText] = []


class TranslationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    translations: list[TranslationText]


class TranslationProvider(Protocol):
    @property
    def name(self) -> str: ...

    def translate(self, batch: TranslationBatch) -> TranslationResult: ...
