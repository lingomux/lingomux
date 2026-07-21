import pytest

from lingomux.errors import InvalidInputError
from lingomux.ocr import tesseract_language_code


@pytest.mark.parametrize(
    ("language", "expected"),
    [("fa", "fas"), ("fa-IR", "fas"), ("en-US", "eng"), ("zh-Hant", "chi_tra")],
)
def test_tesseract_language_mapping(language: str, expected: str) -> None:
    assert tesseract_language_code(language) == expected


def test_tesseract_language_mapping_accepts_native_code() -> None:
    assert tesseract_language_code("fas") == "fas"


def test_tesseract_language_mapping_requires_override_for_unknown() -> None:
    with pytest.raises(InvalidInputError, match="--ocr-language"):
        tesseract_language_code("eo")
