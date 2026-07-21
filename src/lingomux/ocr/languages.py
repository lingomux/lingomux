from __future__ import annotations

from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag

TESSERACT_LANGUAGE_CODES = {
    "ar": "ara",
    "de": "deu",
    "en": "eng",
    "es": "spa",
    "fa": "fas",
    "fr": "fra",
    "he": "heb",
    "hi": "hin",
    "it": "ita",
    "ja": "jpn",
    "ko": "kor",
    "nl": "nld",
    "pl": "pol",
    "pt": "por",
    "ru": "rus",
    "tr": "tur",
    "uk": "ukr",
    "ur": "urd",
    "zh": "chi_sim",
}
TESSERACT_NATIVE_CODES = frozenset(TESSERACT_LANGUAGE_CODES.values())


def tesseract_language_code(language: str) -> str:
    normalized = normalize_language_tag(language)
    primary = normalized.split("-", maxsplit=1)[0]
    if primary in TESSERACT_NATIVE_CODES:
        return primary
    mapped = TESSERACT_LANGUAGE_CODES.get(primary)
    if mapped is None:
        raise InvalidInputError(
            f"No built-in Tesseract language mapping exists for {normalized}; pass --ocr-language"
        )
    if normalized.casefold().startswith("zh-hant"):
        return "chi_tra"
    return mapped
