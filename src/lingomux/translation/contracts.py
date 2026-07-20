from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Annotated, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer


class _FrozenStringMapping(Mapping[str, str]):
    __slots__ = ("_values",)

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)

    def __getitem__(self, key: str) -> str:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _freeze_string_dict(value: Mapping[str, str]) -> Mapping[str, str]:
    return _FrozenStringMapping(value)


ImmutableStringDictionary = Annotated[Mapping[str, str], AfterValidator(_freeze_string_dict)]


class TranslationText(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cue_id: str
    text: str


def _freeze_translation_texts(
    value: Sequence[TranslationText],
) -> Sequence[TranslationText]:
    return tuple(value)


ImmutableTranslationTexts = Annotated[
    Sequence[TranslationText], AfterValidator(_freeze_translation_texts)
]


class TranslationBatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_language: str
    target_language: str
    dialogue_register: str = "natural dialogue"
    glossary: ImmutableStringDictionary = Field(default_factory=dict, validate_default=True)
    context_before: ImmutableTranslationTexts = Field(default_factory=tuple, validate_default=True)
    cues: ImmutableTranslationTexts
    context_after: ImmutableTranslationTexts = Field(default_factory=tuple, validate_default=True)

    @field_serializer("context_before", "cues", "context_after")
    def serialize_text_sequences(self, value: Sequence[TranslationText]) -> list[TranslationText]:
        return list(value)

    @field_serializer("glossary")
    def serialize_glossary(self, value: Mapping[str, str]) -> dict[str, str]:
        return dict(value)


class TranslationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    translations: ImmutableTranslationTexts

    @field_serializer("translations")
    def serialize_translations(self, value: Sequence[TranslationText]) -> list[TranslationText]:
        return list(value)


class TranslationProvider(Protocol):
    @property
    def name(self) -> str: ...

    def translate(self, batch: TranslationBatch) -> TranslationResult: ...
