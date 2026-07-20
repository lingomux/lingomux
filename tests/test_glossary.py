from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.translation.glossary import MAXIMUM_GLOSSARY_BYTES, read_glossary


def test_read_glossary(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain": "کاپیتان"}', encoding="utf-8")

    assert read_glossary(path) == {"Captain": "کاپیتان"}


def test_reject_non_string_glossary_value(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain": 3}', encoding="utf-8")

    with pytest.raises(InvalidInputError, match="must be a string"):
        read_glossary(path)


def test_strip_glossary_terms(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{" Captain ": " فرمانده "}', encoding="utf-8")

    assert read_glossary(path) == {"Captain": "فرمانده"}


def test_reject_casefolded_source_term_collisions(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain": "فرمانده", "captain": "سروان"}', encoding="utf-8")

    with pytest.raises(InvalidInputError, match="unique after Unicode case folding"):
        read_glossary(path)


def test_reject_oversized_glossary(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    with path.open("wb") as output:
        output.truncate(MAXIMUM_GLOSSARY_BYTES + 1)

    with pytest.raises(InvalidInputError, match="1 MB input limit"):
        read_glossary(path)


def test_reject_duplicate_json_keys(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain":"A","Captain":"B"}', encoding="utf-8")

    with pytest.raises(InvalidInputError, match="must be unique"):
        read_glossary(path)
