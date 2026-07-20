import pytest

from lingomux.errors import InvalidInputError
from lingomux.languages import matroska_language_code, normalize_language_tag


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("fa", "fa"),
        ("fas", "fa"),
        ("FA_ir", "fa-IR"),
        ("zh-hant", "zh-Hant"),
        ("deu", "de"),
        ("fre", "fr"),
        ("zho", "zh"),
    ],
)
def test_normalize_language_tag(value: str, expected: str) -> None:
    assert normalize_language_tag(value) == expected


def test_reject_invalid_language_tag() -> None:
    with pytest.raises(InvalidInputError):
        normalize_language_tag("not a tag")


def test_matroska_language_code() -> None:
    assert matroska_language_code("fa-IR") == "fas"
