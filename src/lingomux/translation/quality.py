from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Annotated

import regex
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer

from lingomux.subtitles import Severity, TimedDocument

NUMBER_TOKEN = regex.compile(
    r"(?<!\p{N})[+\-−]?\p{Nd}(?:[\p{Nd}.,٫٬'\u00a0\u202f]*\p{Nd})?(?:\s*[%٪])?"
)
MARKUP_TOKEN = re.compile(r"<[^>\n]+>|\{[^}\n]+\}")
MINIMUM_SOURCE_CONTENT_FOR_COLLAPSE_CHECK = 30
MINIMUM_TRANSLATION_CONTENT_RATIO = 0.1


class TranslationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: Severity
    code: str
    message: str
    cue_id: str | None = None


def _freeze_translation_issues(
    value: Sequence[TranslationIssue],
) -> Sequence[TranslationIssue]:
    return tuple(value)


ImmutableTranslationIssues = Annotated[
    Sequence[TranslationIssue], AfterValidator(_freeze_translation_issues)
]


class TranslationQualityReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cue_count: int
    issues: ImmutableTranslationIssues = Field(default_factory=tuple, validate_default=True)

    @field_serializer("issues")
    def serialize_issues(self, value: Sequence[TranslationIssue]) -> list[TranslationIssue]:
        return list(value)

    @property
    def error_count(self) -> int:
        return sum(issue.severity is Severity.ERROR for issue in self.issues)

    @property
    def warning_count(self) -> int:
        return sum(issue.severity is Severity.WARNING for issue in self.issues)

    def error_summary(self, *, limit: int = 3) -> str:
        errors = [issue for issue in self.issues if issue.severity is Severity.ERROR]
        rendered = [
            f"cue {issue.cue_id}: {issue.message}" if issue.cue_id else issue.message
            for issue in errors[:limit]
        ]
        remaining = len(errors) - len(rendered)
        if remaining > 0:
            rendered.append(f"{remaining} more")
        return "; ".join(rendered)


def check_translation_integrity(
    source: TimedDocument,
    target: TimedDocument,
    *,
    glossary: Mapping[str, str] | None = None,
) -> TranslationQualityReport:
    issues: list[TranslationIssue] = []
    source_by_id = {cue.id: cue for cue in source.cues}
    target_by_id = {cue.id: cue for cue in target.cues}

    source_ids = [cue.id for cue in source.cues]
    target_ids = [cue.id for cue in target.cues]
    if set(source_ids) == set(target_ids) and source_ids != target_ids:
        first_mismatch = next(
            target_id
            for source_id, target_id in zip(source_ids, target_ids, strict=True)
            if source_id != target_id
        )
        issues.append(
            _issue(
                Severity.ERROR,
                "translation-cue-order",
                "Translation changed the cue order",
                first_mismatch,
            )
        )

    for cue in source.cues:
        translated = target_by_id.get(cue.id)
        if translated is None:
            issues.append(
                _issue(
                    Severity.ERROR, "translation-missing-cue", "Translation omitted the cue", cue.id
                )
            )
            continue
        if (translated.start_us, translated.end_us) != (cue.start_us, cue.end_us):
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-timing-changed",
                    "Translation changed the cue timing",
                    cue.id,
                )
            )

        source_numbers = Counter(_number_tokens(cue.text))
        target_numbers = Counter(_number_tokens(translated.text))
        if source_numbers != target_numbers:
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-number-change",
                    "Translation changed or omitted a number",
                    cue.id,
                )
            )

        if MARKUP_TOKEN.findall(cue.text) != MARKUP_TOKEN.findall(translated.text):
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-markup-change",
                    "Translation changed or omitted inline subtitle markup",
                    cue.id,
                )
            )

        if _has_letters(_visible_text(cue.text)) and not _has_letters_or_numbers(
            _visible_text(translated.text)
        ):
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-empty-content",
                    "Translation contains no letters or numbers",
                    cue.id,
                )
            )
        elif _translation_is_extremely_short(cue.text, translated.text):
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-content-collapse",
                    "Translation retains too little lexical content",
                    cue.id,
                )
            )

        for source_term, target_term in (glossary or {}).items():
            if _contains_term(cue.text, source_term) and not _contains_term(
                translated.text, target_term
            ):
                issues.append(
                    _issue(
                        Severity.ERROR,
                        "translation-glossary-miss",
                        f"Translation does not contain the glossary value for {source_term!r}",
                        cue.id,
                    )
                )

        if _comparison_text(cue.text) == _comparison_text(translated.text) and _has_letters(
            cue.text
        ):
            issues.append(
                _issue(
                    Severity.WARNING,
                    "translation-unchanged",
                    "Translation is unchanged from the source cue",
                    cue.id,
                )
            )

    for cue in target.cues:
        if cue.id not in source_by_id:
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-unexpected-cue",
                    "Translation returned an unexpected cue",
                    cue.id,
                )
            )

    issues.extend(_repeated_output_issues(source, target))
    return TranslationQualityReport(cue_count=len(source.cues), issues=issues)


def _number_tokens(text: str) -> list[str]:
    return [_canonical_number(match.group()) for match in NUMBER_TOKEN.finditer(text)]


def _canonical_number(token: str) -> str:
    compact = token.replace(" ", "")
    percent = compact.endswith(("%", "٪"))
    if percent:
        compact = compact[:-1]
    sign = ""
    if compact.startswith(("+", "-", "−")):
        sign = "-" if compact[0] in {"-", "−"} else "+"
        compact = compact[1:]

    decimal_index = _decimal_separator_index(compact)
    if decimal_index is None:
        integer_digits = _decimal_digits(compact)
        fractional_digits = ""
    else:
        integer_digits = _decimal_digits(compact[:decimal_index])
        fractional_digits = _decimal_digits(compact[decimal_index + 1 :]).rstrip("0")
    integer_digits = integer_digits.lstrip("0") or "0"
    fraction = f".{fractional_digits}" if fractional_digits else ""
    suffix = "%" if percent else ""
    return f"{sign}{integer_digits}{fraction}{suffix}"


def _decimal_separator_index(token: str) -> int | None:
    if "٫" in token:
        return token.rfind("٫")
    if "." in token and "," in token:
        return max(token.rfind("."), token.rfind(","))
    if "." in token:
        parts = token.split(".")
        if len(parts) > 2 and _looks_grouped(parts):
            return None
        return token.rfind(".")
    if "," in token:
        parts = token.split(",")
        if _looks_grouped(parts):
            return None
        return token.rfind(",")
    return None


def _looks_grouped(parts: list[str]) -> bool:
    return (
        1 <= len(_decimal_digits(parts[0])) <= 3
        and len(parts) > 1
        and all(len(_decimal_digits(part)) == 3 for part in parts[1:])
    )


def _decimal_digits(text: str) -> str:
    digits: list[str] = []
    for character in text:
        try:
            digits.append(str(unicodedata.decimal(character)))
        except (TypeError, ValueError):
            continue
    return "".join(digits)


def _contains_term(text: str, term: str) -> bool:
    case_sensitive = len([character for character in term if character.isalpha()]) >= 2 and all(
        not character.isalpha() or character.isupper() for character in term
    )
    candidate = " ".join(unicodedata.normalize("NFKC", text).split())
    expected = " ".join(unicodedata.normalize("NFKC", term).split())
    if not case_sensitive:
        candidate = candidate.casefold()
        expected = expected.casefold()
    if not expected:
        return False
    pattern = re.escape(expected)
    if expected[0].isalnum():
        pattern = rf"(?<!\w){pattern}"
    if expected[-1].isalnum():
        pattern = rf"{pattern}(?!\w)"
    return re.search(pattern, candidate) is not None


def _comparison_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(normalized.split())


def _has_letters(text: str) -> bool:
    return any(character.isalpha() for character in text)


def _has_letters_or_numbers(text: str) -> bool:
    return any(character.isalpha() or character.isdecimal() for character in text)


def _visible_text(text: str) -> str:
    return MARKUP_TOKEN.sub("", text)


def _translation_is_extremely_short(source: str, target: str) -> bool:
    source_count = _lexical_character_count(_visible_text(source))
    target_count = _lexical_character_count(_visible_text(target))
    return (
        source_count >= MINIMUM_SOURCE_CONTENT_FOR_COLLAPSE_CHECK
        and target_count > 0
        and target_count / source_count < MINIMUM_TRANSLATION_CONTENT_RATIO
    )


def _lexical_character_count(text: str) -> int:
    return sum(character.isalpha() or character.isdecimal() for character in text)


def _repeated_output_issues(
    source: TimedDocument,
    target: TimedDocument,
) -> list[TranslationIssue]:
    source_by_id = {cue.id: cue for cue in source.cues}
    issues: list[TranslationIssue] = []
    run: list[str] = []
    previous_text: str | None = None

    def finish_run() -> None:
        if len(run) < 3:
            return
        source_texts = {
            _comparison_text(source_by_id[cue_id].text) for cue_id in run if cue_id in source_by_id
        }
        if len(source_texts) > 1:
            issues.append(
                _issue(
                    Severity.WARNING,
                    "translation-repeated-output",
                    f"The same translation was returned for {len(run)} consecutive cues",
                    run[0],
                )
            )

    for cue in target.cues:
        current_text = _comparison_text(cue.text)
        if current_text == previous_text:
            run.append(cue.id)
        else:
            finish_run()
            run = [cue.id]
            previous_text = current_text
    finish_run()
    return issues


def _issue(
    severity: Severity,
    code: str,
    message: str,
    cue_id: str,
) -> TranslationIssue:
    return TranslationIssue(severity=severity, code=code, message=message, cue_id=cue_id)
