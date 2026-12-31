from __future__ import annotations

from collections.abc import Callable

import pytest

from lingomux.errors import ProviderResponseError, TranslationPairUnavailableError
from lingomux.translation import (
    ArgosProvider,
    ProviderOperation,
    TranslationBatch,
    TranslationText,
)


class FixtureTranslation:
    def __init__(self, translate: Callable[[str], str]) -> None:
        self._translate = translate

    def translate(self, text: str) -> str:
        return self._translate(text)


class FixtureArgos:
    def __init__(self, translation: FixtureTranslation) -> None:
        self.translation = translation
        self.requested: tuple[str, str] | None = None

    def get_translation_from_codes(
        self,
        source_code: str,
        target_code: str,
    ) -> FixtureTranslation:
        self.requested = (source_code, target_code)
        return self.translation


def _batch() -> TranslationBatch:
    return TranslationBatch(
        source_language="en-US",
        target_language="fa-IR",
        cues=[
            TranslationText(cue_id="8", text="Good morning"),
            TranslationText(cue_id="9", text="Good night"),
        ],
    )


def test_argos_translates_each_cue_without_changing_ids() -> None:
    module = FixtureArgos(FixtureTranslation(lambda text: f"ترجمه {text}"))
    provider = ArgosProvider(loader=lambda: module)

    result = provider.translate(_batch())

    assert module.requested == ("en", "fa")
    assert [item.cue_id for item in result.translations] == ["8", "9"]
    assert [item.text for item in result.translations] == [
        "ترجمه Good morning",
        "ترجمه Good night",
    ]


def test_argos_reports_local_capabilities() -> None:
    capabilities = ArgosProvider(loader=lambda: FixtureArgos(FixtureTranslation(str))).capabilities

    assert capabilities.name == "argos"
    assert capabilities.operation is ProviderOperation.LOCAL
    assert capabilities.requires_network_consent is False


def test_argos_preserves_markup_without_translating_it() -> None:
    translated_segments: list[str] = []

    def translate(text: str) -> str:
        translated_segments.append(text)
        return text.upper()

    provider = ArgosProvider(loader=lambda: FixtureArgos(FixtureTranslation(translate)))
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        cues=[
            TranslationText(
                cue_id="10",
                text="<i>Good morning</i>\n{\\an8}Good night.",
            )
        ],
    )

    result = provider.translate(batch)

    assert translated_segments == ["Good morning", "Good night."]
    assert result.translations[0].text == "<i>GOOD MORNING</i>\n{\\an8}GOOD NIGHT."


def test_argos_preserves_spacing_around_inline_markup() -> None:
    provider = ArgosProvider(
        loader=lambda: FixtureArgos(FixtureTranslation(lambda text: text.upper()))
    )
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        cues=[TranslationText(cue_id="10", text="Hello <b>there</b> !")],
    )

    result = provider.translate(batch)

    assert result.translations[0].text == "HELLO <b>THERE</b> !"


def test_argos_rejects_empty_visible_text_around_markup() -> None:
    provider = ArgosProvider(loader=lambda: FixtureArgos(FixtureTranslation(lambda _text: "")))
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        cues=[TranslationText(cue_id="10", text="<i>Hello</i>")],
    )

    with pytest.raises(ProviderResponseError, match="empty text for cue 10"):
        provider.translate(batch)


@pytest.mark.parametrize("error_type", [None, AttributeError, ValueError])
def test_argos_rejects_a_missing_language_path(error_type: type[Exception] | None) -> None:
    class MissingPair:
        def get_translation_from_codes(
            self,
            source_code: str,
            target_code: str,
        ) -> None:
            if error_type is not None:
                raise error_type(f"missing {source_code} {target_code}")

    with pytest.raises(TranslationPairUnavailableError, match="no installed translation path"):
        ArgosProvider(loader=MissingPair).translate(_batch())


def test_argos_rejects_empty_translation_text() -> None:
    module = FixtureArgos(FixtureTranslation(lambda _text: "  "))

    with pytest.raises(ProviderResponseError, match="empty text for cue 8"):
        ArgosProvider(loader=lambda: module).translate(_batch())
