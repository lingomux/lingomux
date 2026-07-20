from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Annotated, Protocol

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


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

    @model_validator(mode="after")
    def reject_blocked_controls(self) -> TranslationResult:
        for translation in self.translations:
            if any(_is_blocked_provider_character(character) for character in translation.text):
                raise ValueError(
                    f"translation {translation.cue_id} contains a blocked control character"
                )
        return self

    @field_serializer("translations")
    def serialize_translations(self, value: Sequence[TranslationText]) -> list[TranslationText]:
        return list(value)


def _is_blocked_provider_character(character: str) -> bool:
    codepoint = ord(character)
    return (
        (codepoint < 0x20 and character not in {"\t", "\n"})
        or 0x7F <= codepoint <= 0x9F
        or 0xD800 <= codepoint <= 0xDFFF
        or character in BIDI_CONTROLS
    )


class TranslationProvider(Protocol):
    @property
    def name(self) -> str: ...

    def translate(self, batch: TranslationBatch) -> TranslationResult: ...


def provider_contract_versions(provider: TranslationProvider) -> tuple[str, str]:
    return (
        _provider_version(provider, "prompt_version"),
        _provider_version(provider, "response_schema_version"),
    )


def _provider_version(provider: object, attribute: str) -> str:
    value = getattr(provider, attribute, None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "unspecified"
