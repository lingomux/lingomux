from __future__ import annotations

import re
import unicodedata
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field

from lingomux.subtitles import Severity, TimedDocument


class TranslationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: Severity
    code: str
    message: str
    cue_id: str | None = None


class TranslationQualityReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cue_count: int
    issues: list[TranslationIssue] = Field(default_factory=list[TranslationIssue])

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
    glossary: dict[str, str] | None = None,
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

        source_numbers = Counter(_number_sequences(cue.text))
        target_numbers = Counter(_number_sequences(translated.text))
        if source_numbers != target_numbers:
            issues.append(
                _issue(
                    Severity.ERROR,
                    "translation-number-change",
                    "Translation changed or omitted a number",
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


def _number_sequences(text: str) -> list[str]:
    sequences: list[str] = []
    current: list[str] = []
    for character in text:
        try:
            current.append(str(unicodedata.decimal(character)))
        except (TypeError, ValueError):
            if current:
                sequences.append("".join(current))
                current = []
    if current:
        sequences.append("".join(current))
    return sequences


def _contains_term(text: str, term: str) -> bool:
    candidate = _comparison_text(text)
    expected = _comparison_text(term)
    if not expected:
        return False
    pattern = re.escape(expected)
    if expected[0].isalnum():
        pattern = rf"(?<!\w){pattern}"
    if expected[-1].isalnum():
        pattern = rf"{pattern}(?!\w)"
    return re.search(pattern, candidate, flags=re.IGNORECASE) is not None


def _comparison_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(normalized.split())


def _has_letters(text: str) -> bool:
    return any(character.isalpha() for character in text)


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
