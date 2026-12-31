from __future__ import annotations

import importlib
import re
from collections.abc import Callable
from typing import Protocol, cast

from lingomux.errors import (
    ExternalToolError,
    ProviderResponseError,
    TranslationPairUnavailableError,
)
from lingomux.languages import normalize_language_tag
from lingomux.translation.capabilities import (
    LanguageSupportPolicy,
    ProviderCapabilities,
    ProviderContractVersions,
    ProviderOperation,
)
from lingomux.translation.contracts import TranslationBatch, TranslationResult, TranslationText

ARGOS_PROMPT_VERSION = "argos-cue-v2"
ARGOS_RESPONSE_VERSION = "translation-result-v1"
MARKUP_TOKEN = re.compile(r"<[^>\n]+>|\{[^}\n]+\}")
ARGOS_CAPABILITIES = ProviderCapabilities(
    name="argos",
    operation=ProviderOperation.LOCAL,
    structured_output=True,
    language_support=LanguageSupportPolicy.MODEL_DEPENDENT,
    requires_network_consent=False,
    contracts=ProviderContractVersions(
        prompt_version=ARGOS_PROMPT_VERSION,
        response_schema_version=ARGOS_RESPONSE_VERSION,
    ),
)


class ArgosTranslation(Protocol):
    def translate(self, text: str) -> str: ...


class ArgosModule(Protocol):
    def get_translation_from_codes(
        self,
        source_code: str,
        target_code: str,
    ) -> ArgosTranslation | None: ...


ArgosLoader = Callable[[], ArgosModule]


class ArgosProvider:
    def __init__(self, *, loader: ArgosLoader | None = None) -> None:
        self._loader = loader or _load_argos

    @property
    def name(self) -> str:
        return "argos"

    @property
    def prompt_version(self) -> str:
        return ARGOS_PROMPT_VERSION

    @property
    def response_schema_version(self) -> str:
        return ARGOS_RESPONSE_VERSION

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ARGOS_CAPABILITIES

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        source = _base_language(batch.source_language)
        target = _base_language(batch.target_language)
        module = self._loader()
        try:
            translation = module.get_translation_from_codes(source, target)
        except (AttributeError, LookupError, StopIteration, ValueError):
            translation = None
        except RuntimeError as error:
            raise ExternalToolError(
                f"Argos could not load translation from {source} to {target}"
            ) from error
        if translation is None:
            raise TranslationPairUnavailableError(
                f"Argos has no installed translation path from {source} to {target}"
            )

        translated: list[TranslationText] = []
        for cue in batch.cues:
            try:
                text = _translate_preserving_markup(translation, cue.text).strip()
            except (RuntimeError, ValueError) as error:
                raise ExternalToolError(f"Argos could not translate cue {cue.cue_id}") from error
            if not MARKUP_TOKEN.sub("", text).strip():
                raise ProviderResponseError(f"Argos returned empty text for cue {cue.cue_id}")
            translated.append(TranslationText(cue_id=cue.cue_id, text=text))
        return TranslationResult(translations=translated)


def _load_argos() -> ArgosModule:
    try:
        module = importlib.import_module("argostranslate.translate")
    except ImportError as error:
        raise ExternalToolError(
            "Argos Translate is not installed in this Python environment"
        ) from error
    return cast(ArgosModule, module)


def _base_language(language: str) -> str:
    return normalize_language_tag(language).split("-", maxsplit=1)[0]


def _translate_preserving_markup(translation: ArgosTranslation, text: str) -> str:
    translated_parts: list[str] = []
    position = 0
    for match in MARKUP_TOKEN.finditer(text):
        translated_parts.append(
            _translate_visible_segment(translation, text[position : match.start()])
        )
        translated_parts.append(match.group())
        position = match.end()
    translated_parts.append(_translate_visible_segment(translation, text[position:]))
    return "".join(translated_parts)


def _translate_visible_segment(translation: ArgosTranslation, text: str) -> str:
    if not any(character.isalnum() for character in text):
        return text
    leading_length = len(text) - len(text.lstrip())
    trailing_length = len(text) - len(text.rstrip())
    content_end = len(text) - trailing_length if trailing_length else len(text)
    translated = translation.translate(text[leading_length:content_end]).strip()
    return f"{text[:leading_length]}{translated}{text[content_end:]}"
