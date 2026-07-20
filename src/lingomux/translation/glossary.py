from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from lingomux.errors import InvalidInputError


def read_glossary(path: Path) -> dict[str, str]:
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidInputError(f"Cannot read glossary JSON: {path}") from error
    if not isinstance(parsed, dict):
        raise InvalidInputError("Glossary must be a JSON object of source and target strings")
    raw = cast(dict[object, object], parsed)
    glossary: dict[str, str] = {}
    for source, target in raw.items():
        if not isinstance(source, str) or not isinstance(target, str):
            raise InvalidInputError("Every glossary key and value must be a string")
        if not source.strip() or not target.strip():
            raise InvalidInputError("Glossary entries cannot be blank")
        glossary[source] = target
    return glossary
