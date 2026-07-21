from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Protocol, cast

from lingomux.errors import ExternalToolError, ProviderResponseError
from lingomux.languages import normalize_language_tag
from lingomux.translation.capabilities import (
    LanguageSupportPolicy,
    ProviderCapabilities,
    ProviderContractVersions,
    ProviderOperation,
)
from lingomux.translation.contracts import TranslationBatch, TranslationResult, TranslationText

ARGOS_PROMPT_VERSION = "argos-cue-v1"
ARGOS_RESPONSE_VERSION = "translation-result-v1"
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
    ) -> ArgosTranslation: ...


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
        try:
            translation = self._loader().get_translation_from_codes(source, target)
        except (LookupError, RuntimeError, StopIteration, ValueError) as error:
            raise ExternalToolError(
                f"Argos has no installed translation path from {source} to {target}"
            ) from error

        translated: list[TranslationText] = []
        for cue in batch.cues:
            try:
                text = translation.translate(cue.text).strip()
            except (RuntimeError, ValueError) as error:
                raise ExternalToolError(f"Argos could not translate cue {cue.cue_id}") from error
            if not text:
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
