from __future__ import annotations

from lingomux.errors import InvalidInputError

LANGUAGE_ALIASES: dict[str, str] = {
    "ara": "ar",
    "chi": "zh",
    "ces": "cs",
    "cze": "cs",
    "deu": "de",
    "dut": "nl",
    "ell": "el",
    "eng": "en",
    "fas": "fa",
    "fra": "fr",
    "fre": "fr",
    "ger": "de",
    "gre": "el",
    "heb": "he",
    "hin": "hi",
    "ind": "id",
    "ita": "it",
    "jpn": "ja",
    "kor": "ko",
    "nld": "nl",
    "per": "fa",
    "pes": "fa",
    "por": "pt",
    "pol": "pl",
    "prs": "fa-AF",
    "rus": "ru",
    "spa": "es",
    "swe": "sv",
    "tha": "th",
    "tur": "tr",
    "ukr": "uk",
    "vie": "vi",
    "zho": "zh",
}

MATROSKA_LANGUAGE_CODES: dict[str, str] = {
    "ar": "ara",
    "cs": "ces",
    "de": "deu",
    "el": "ell",
    "en": "eng",
    "es": "spa",
    "fa": "fas",
    "fr": "fra",
    "he": "heb",
    "hi": "hin",
    "id": "ind",
    "it": "ita",
    "ja": "jpn",
    "ko": "kor",
    "nl": "nld",
    "pl": "pol",
    "pt": "por",
    "ru": "rus",
    "sv": "swe",
    "th": "tha",
    "tr": "tur",
    "uk": "ukr",
    "vi": "vie",
    "zh": "zho",
}

GRANDFATHERED_ALIASES: dict[str, str] = {
    "art-lojban": "jbo",
    "cel-gaulish": "cel-gaulish",
    "en-gb-oed": "en-GB-oxendict",
    "i-ami": "ami",
    "i-bnn": "bnn",
    "i-default": "i-default",
    "i-enochian": "i-enochian",
    "i-hak": "hak",
    "i-klingon": "tlh",
    "i-lux": "lb",
    "i-mingo": "i-mingo",
    "i-navajo": "nv",
    "i-pwn": "pwn",
    "i-tao": "tao",
    "i-tay": "tay",
    "i-tsu": "tsu",
    "no-bok": "nb",
    "no-nyn": "nn",
    "sgn-be-fr": "sfb",
    "sgn-be-nl": "vgt",
    "sgn-ch-de": "sgg",
    "zh-guoyu": "cmn",
    "zh-hakka": "hak",
    "zh-min": "zh-min",
    "zh-min-nan": "nan",
    "zh-xiang": "hsn",
}

RTL_LANGUAGE_BASES = frozenset(
    {
        "ar",
        "arc",
        "ckb",
        "dv",
        "fa",
        "he",
        "ks",
        "ps",
        "sd",
        "syr",
        "ug",
        "ur",
        "yi",
    }
)
RTL_SCRIPTS = frozenset(
    {
        "Adlm",
        "Arab",
        "Hebr",
        "Mand",
        "Nkoo",
        "Rohg",
        "Samr",
        "Syrc",
        "Thaa",
    }
)
LTR_SCRIPTS = frozenset({"Cyrl", "Grek", "Latn"})


def normalize_language_tag(value: str) -> str:
    candidate = value.strip().replace("_", "-")
    if not candidate:
        raise InvalidInputError("Language tag cannot be empty")
    if not candidate.isascii():
        raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
    grandfathered = GRANDFATHERED_ALIASES.get(candidate.lower())
    if grandfathered:
        return grandfathered
    alias = LANGUAGE_ALIASES.get(candidate.lower())
    if alias:
        return alias
    parts = candidate.split("-")
    if any(not part for part in parts):
        raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
    if parts[0].lower() == "x":
        if len(parts) < 2 or not all(_valid_subtag(part, 1, 8) for part in parts[1:]):
            raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
        return "-".join(part.lower() for part in parts)

    primary_alias = LANGUAGE_ALIASES.get(parts[0].lower())
    if primary_alias and "-" not in primary_alias:
        parts[0] = primary_alias
    if not 2 <= len(parts[0]) <= 8 or not parts[0].isalpha():
        raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")

    normalized = [parts[0].lower()]
    position = 1
    if len(parts[0]) <= 3:
        extlang_count = 0
        while (
            position < len(parts)
            and len(parts[position]) == 3
            and parts[position].isalpha()
            and extlang_count < 3
        ):
            normalized.append(parts[position].lower())
            position += 1
            extlang_count += 1

    if position < len(parts) and len(parts[position]) == 4 and parts[position].isalpha():
        normalized.append(parts[position].title())
        position += 1
    if position < len(parts) and (
        (len(parts[position]) == 2 and parts[position].isalpha())
        or (len(parts[position]) == 3 and parts[position].isdigit())
    ):
        normalized.append(parts[position].upper())
        position += 1

    variants: set[str] = set()
    while position < len(parts) and _valid_variant(parts[position]):
        variant = parts[position].lower()
        if variant in variants:
            raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
        variants.add(variant)
        normalized.append(variant)
        position += 1

    extensions: set[str] = set()
    while position < len(parts) and len(parts[position]) == 1 and parts[position].isalnum():
        singleton = parts[position].lower()
        if singleton == "x":
            break
        if singleton in extensions:
            raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
        extensions.add(singleton)
        normalized.append(singleton)
        position += 1
        extension_start = position
        while position < len(parts) and _valid_subtag(parts[position], 2, 8):
            normalized.append(parts[position].lower())
            position += 1
        if position == extension_start:
            raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")

    if position < len(parts) and parts[position].lower() == "x":
        normalized.append("x")
        position += 1
        private_start = position
        while position < len(parts) and _valid_subtag(parts[position], 1, 8):
            normalized.append(parts[position].lower())
            position += 1
        if position == private_start:
            raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")

    if position != len(parts):
        raise InvalidInputError(f"Invalid BCP 47 language tag: {value}")
    return "-".join(normalized)


def normalize_translation_target(value: str) -> str:
    normalized = normalize_language_tag(value)
    if normalized == "und":
        raise InvalidInputError("Translation target language cannot be undetermined")
    return normalized


def languages_match(left: str, right: str) -> bool:
    try:
        normalized_left = normalize_language_tag(left)
        normalized_right = normalize_language_tag(right)
    except InvalidInputError:
        return False
    if normalized_left == normalized_right:
        return True
    left_parts = normalized_left.split("-")
    right_parts = normalized_right.split("-")
    if left_parts[0] != right_parts[0]:
        return False
    return len(left_parts) == 1 or len(right_parts) == 1


def is_rtl_language(language: str) -> bool:
    """Return true when a language tag uses a right-to-left script."""
    normalized = normalize_language_tag(language)
    parts = normalized.split("-")
    script = next(
        (part for part in parts[1:] if len(part) == 4 and part.isalpha()),
        None,
    )
    if script in RTL_SCRIPTS:
        return True
    if script in LTR_SCRIPTS:
        return False
    return parts[0] in RTL_LANGUAGE_BASES


def _valid_variant(part: str) -> bool:
    return (5 <= len(part) <= 8 and part.isalnum()) or (
        len(part) == 4 and part[0].isdigit() and part.isalnum()
    )


def _valid_subtag(part: str, minimum: int, maximum: int) -> bool:
    return minimum <= len(part) <= maximum and part.isalnum()


def matroska_language_code(language: str) -> str:
    tag = normalize_language_tag(language)
    if "-" in tag:
        return tag
    return MATROSKA_LANGUAGE_CODES.get(tag.split("-", maxsplit=1)[0], tag)


def media_language_code(language: str, format_name: str) -> str:
    normalized = normalize_language_tag(language)
    container_names = {name.strip().lower() for name in format_name.split(",")}
    if container_names.intersection({"matroska", "webm"}):
        return matroska_language_code(normalized)
    if container_names.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}):
        base_language = normalized.split("-", maxsplit=1)[0]
        return MATROSKA_LANGUAGE_CODES.get(base_language, base_language)
    return normalized
