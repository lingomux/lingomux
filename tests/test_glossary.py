from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.translation.glossary import read_glossary


def test_read_glossary(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain": "کاپیتان"}', encoding="utf-8")

    assert read_glossary(path) == {"Captain": "کاپیتان"}


def test_reject_non_string_glossary_value(tmp_path: Path) -> None:
    path = tmp_path / "glossary.json"
    path.write_text('{"Captain": 3}', encoding="utf-8")

    with pytest.raises(InvalidInputError, match="must be a string"):
        read_glossary(path)
