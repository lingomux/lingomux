from __future__ import annotations

import re

from lingomux.errors import InvalidInputError

LANGUAGE_ALIASES: dict[str, str] = {
    "ara": "ar",
    "chi": "zh",
    "deu": "de",
    "eng": "en",
    "fas": "fa",
    "fra": "fr",
    "fre": "fr",
    "ger": "de",
    "hin": "hi",
    "ita": "it",
    "jpn": "ja",
    "kor": "ko",
    "per": "fa",
    "pes": "fa",
    "por": "pt",
    "prs": "fa-AF",
    "rus": "ru",
    "spa": "es",
    "tur": "tr",
    "zho": "zh",
}

MATROSKA_LANGUAGE_CODES: dict[str, str] = {
    "ar": "ara",
    "de": "deu",
    "en": "eng",
    "es": "spa",
    "fa": "fas",
    "fr": "fra",
    "hi": "hin",
    "it": "ita",
    "ja": "jpn",
    "ko": "kor",
    "pt": "por",
    "ru": "rus",
    "tr": "tur",
    "zh": "zho",
}

LANGUAGE_TAG = re.compile(
    r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?(?:-[A-Za-z0-9]{5,8})*$"
)


def normalize_language_tag(value: str) -> str:
    candidate = value.strip().replace("_", "-")
    if not candidate:
        raise InvalidInputError("Language tag cannot be empty")
    alias = LANGUAGE_ALIASES.get(candidate.lower())
    if alias:
        return alias
    if candidate.lower() == "und":
        return "und"
    if not LANGUAGE_TAG.fullmatch(candidate):
        raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")

    parts = candidate.split("-")
    normalized = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 4 and part.isalpha():
            normalized.append(part.title())
        elif (len(part) == 2 and part.isalpha()) or (len(part) == 3 and part.isdigit()):
            normalized.append(part.upper())
        else:
            normalized.append(part.lower())
    return "-".join(normalized)


def matroska_language_code(language: str) -> str:
    tag = normalize_language_tag(language)
    return MATROSKA_LANGUAGE_CODES.get(tag.split("-", maxsplit=1)[0], tag)
