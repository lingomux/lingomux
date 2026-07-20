from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import cast

from lingomux.errors import InvalidInputError

MAXIMUM_GLOSSARY_BYTES = 1_000_000


def read_glossary(path: Path) -> dict[str, str]:
    try:
        with path.open("rb") as source:
            raw_content = source.read(MAXIMUM_GLOSSARY_BYTES + 1)
        if len(raw_content) > MAXIMUM_GLOSSARY_BYTES:
            raise InvalidInputError("Glossary exceeds the 1 MB input limit")
        parsed: object = json.loads(
            raw_content.decode("utf-8-sig"),
            object_pairs_hook=_unique_object,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidInputError(f"Cannot read glossary JSON: {path}") from error
    if not isinstance(parsed, dict):
        raise InvalidInputError("Glossary must be a JSON object of source and target strings")
    raw = cast(dict[object, object], parsed)
    glossary: dict[str, str] = {}
    normalized_sources: set[str] = set()
    for source, target in raw.items():
        if not isinstance(source, str) or not isinstance(target, str):
            raise InvalidInputError("Every glossary key and value must be a string")
        if not source.strip() or not target.strip():
            raise InvalidInputError("Glossary entries cannot be blank")
        clean_source = source.strip()
        clean_target = target.strip()
        normalized_source = " ".join(unicodedata.normalize("NFKC", clean_source).casefold().split())
        if normalized_source in normalized_sources:
            raise InvalidInputError(
                "Glossary source terms must be unique after Unicode case folding"
            )
        normalized_sources.add(normalized_source)
        glossary[clean_source] = clean_target
    return glossary


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidInputError("Glossary source terms must be unique")
        result[key] = value
    return result
