import pytest

from lingomux.errors import InvalidInputError
from lingomux.languages import (
    is_rtl_language,
    languages_match,
    matroska_language_code,
    media_language_code,
    normalize_language_tag,
    normalize_translation_target,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("fa", "fa"),
        ("fas", "fa"),
        ("FA_ir", "fa-IR"),
        ("zh-hant", "zh-Hant"),
        ("deu", "de"),
        ("nld", "nl"),
        ("swe", "sv"),
        ("pol", "pl"),
        ("ell", "el"),
        ("heb", "he"),
        ("ukr", "uk"),
        ("vie", "vi"),
        ("tha", "th"),
        ("ind", "id"),
        ("ces", "cs"),
        ("fre", "fr"),
        ("zho", "zh"),
        ("eng-US", "en-US"),
        ("de-1901", "de-1901"),
        ("en-u-nu-arab", "en-u-nu-arab"),
        ("x-studio-test", "x-studio-test"),
        ("art-lojban", "jbo"),
        ("cel-gaulish", "cel-gaulish"),
        ("en-GB-oed", "en-GB-oxendict"),
        ("i-ami", "ami"),
        ("i-bnn", "bnn"),
        ("i-default", "i-default"),
        ("i-enochian", "i-enochian"),
        ("i-hak", "hak"),
        ("i-klingon", "tlh"),
        ("i-lux", "lb"),
        ("i-mingo", "i-mingo"),
        ("i-navajo", "nv"),
        ("i-pwn", "pwn"),
        ("i-tao", "tao"),
        ("i-tay", "tay"),
        ("i-tsu", "tsu"),
        ("no-bok", "nb"),
        ("no-nyn", "nn"),
        ("sgn-BE-FR", "sfb"),
        ("sgn-BE-NL", "vgt"),
        ("sgn-CH-DE", "sgg"),
        ("zh-guoyu", "cmn"),
        ("zh-hakka", "hak"),
        ("zh-min", "zh-min"),
        ("zh-min-nan", "nan"),
        ("zh-xiang", "hsn"),
    ],
)
def test_normalize_language_tag(value: str, expected: str) -> None:
    assert normalize_language_tag(value) == expected


def test_reject_invalid_language_tag() -> None:
    with pytest.raises(InvalidInputError):
        normalize_language_tag("not a tag")


@pytest.mark.parametrize(
    "value",
    [
        "sl-rozaj-rozaj",
        "en-u-ca-u-nu-arab",
        "en-u",
        "x",
        "en--US",
        "éé",
        "en-１２３",
        "el-αβγδε",
        "fa-x-خصوصی",
    ],
)
def test_reject_malformed_or_duplicate_subtags(value: str) -> None:
    with pytest.raises(InvalidInputError):
        normalize_language_tag(value)


def test_reject_undetermined_translation_target() -> None:
    with pytest.raises(InvalidInputError, match="cannot be undetermined"):
        normalize_translation_target("und")


def test_matroska_language_code() -> None:
    assert matroska_language_code("fa") == "fas"
    assert matroska_language_code("fa-IR") == "fa-IR"
    assert matroska_language_code("zh-Hant") == "zh-Hant"


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("eng", "en", True),
        ("en", "en-US", True),
        ("en-GB", "en-US", False),
        ("fa-Arab", "fa-Latn", False),
        ("und", "en", False),
        ("invalid value", "en", False),
    ],
)
def test_languages_match(left: str, right: str, expected: bool) -> None:
    assert languages_match(left, right) is expected


def test_media_language_code_uses_container_capabilities() -> None:
    assert media_language_code("fa-IR", "matroska,webm") == "fa-IR"
    assert media_language_code("fa-IR", "mov,mp4,m4a,3gp,3g2,mj2") == "fas"
    assert media_language_code("en-US", "mov,mp4,m4a,3gp,3g2,mj2") == "eng"


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("fa", True),
        ("ar-EG", True),
        ("he", True),
        ("ur", True),
        ("az-Arab", True),
        ("ku-Arab", True),
        ("ku-Latn", False),
        ("fa-Latn", False),
        ("en", False),
    ],
)
def test_language_direction(language: str, expected: bool) -> None:
    assert is_rtl_language(language) is expected
