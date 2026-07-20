from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated

import regex
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

from lingomux.subtitles.models import SubtitleCue, TimedDocument
from lingomux.subtitles.persian import persian_text_issues

MARKUP = re.compile(r"<[^>]+>|\{[^}]+\}")
PERSIAN_SCRIPT_LETTER = re.compile(r"[\u0620-\u063f\u0641-\u064a\u066e-\u06d3\u06fa-\u06ff]")
MINIMUM_DOCUMENT_LETTERS_FOR_SCRIPT_CHECK = 12
MINIMUM_PERSIAN_SCRIPT_RATIO = 0.3


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class SubtitleIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: Severity
    code: str
    message: str
    cue_id: str | None = None


def _freeze_issues(value: Sequence[SubtitleIssue]) -> Sequence[SubtitleIssue]:
    return tuple(value)


ImmutableSubtitleIssues = Annotated[Sequence[SubtitleIssue], AfterValidator(_freeze_issues)]


class LintProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_characters_per_second: float = Field(default=20.0, gt=0, allow_inf_nan=False)
    max_graphemes_per_line: int = Field(default=42, gt=0)
    max_lines: int = Field(default=2, gt=0)
    min_duration_us: int = Field(default=500_000, gt=0)
    max_duration_us: int = Field(default=10_000_000, gt=0)
    min_gap_us: int = Field(default=80_000, gt=0)

    @model_validator(mode="after")
    def validate_duration_range(self) -> LintProfile:
        if self.min_duration_us > self.max_duration_us:
            raise ValueError("minimum cue duration cannot exceed maximum cue duration")
        return self


class LintReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cue_count: int
    issues: ImmutableSubtitleIssues = Field(default_factory=tuple, validate_default=True)

    @field_serializer("issues")
    def serialize_issues(self, value: Sequence[SubtitleIssue]) -> list[SubtitleIssue]:
        return list(value)

    @property
    def error_count(self) -> int:
        return sum(issue.severity is Severity.ERROR for issue in self.issues)

    @property
    def warning_count(self) -> int:
        return sum(issue.severity is Severity.WARNING for issue in self.issues)


def lint_document(
    document: TimedDocument,
    *,
    profile: LintProfile | None = None,
) -> LintReport:
    rules = profile or LintProfile()
    issues: list[SubtitleIssue] = []
    if not document.cues:
        issues.append(
            SubtitleIssue(
                severity=Severity.ERROR,
                code="empty-document",
                message="Subtitle contains no cues",
            )
        )
    previous: SubtitleCue | None = None
    for cue in document.cues:
        if previous is not None:
            if cue.start_us < previous.start_us:
                issues.append(
                    _issue(Severity.ERROR, "cue-order", "Cue starts before the prior cue", cue)
                )
            if cue.start_us < previous.end_us:
                overlap_ms = (previous.end_us - cue.start_us) / 1_000
                issues.append(
                    _issue(
                        Severity.ERROR,
                        "cue-overlap",
                        f"Cue overlaps the prior cue by {overlap_ms:.0f} ms",
                        cue,
                    )
                )
            elif cue.start_us - previous.end_us < rules.min_gap_us:
                gap_ms = (cue.start_us - previous.end_us) / 1_000
                issues.append(
                    _issue(
                        Severity.WARNING,
                        "short-gap",
                        f"Gap from the prior cue is {gap_ms:.0f} ms",
                        cue,
                    )
                )
        issues.extend(_cue_issues(cue, rules, document.language))
        previous = cue
    issues.extend(_document_issues(document))
    return LintReport(cue_count=len(document.cues), issues=issues)


def _cue_issues(cue: SubtitleCue, profile: LintProfile, language: str) -> list[SubtitleIssue]:
    issues: list[SubtitleIssue] = []
    if cue.duration_us < profile.min_duration_us:
        minimum_ms = profile.min_duration_us / 1_000
        issues.append(
            _issue(
                Severity.WARNING,
                "short-duration",
                f"Cue is shorter than {minimum_ms:g} ms",
                cue,
            )
        )
    if cue.duration_us > profile.max_duration_us:
        maximum_seconds = profile.max_duration_us / 1_000_000
        issues.append(
            _issue(
                Severity.WARNING,
                "long-duration",
                f"Cue is longer than {maximum_seconds:g} seconds",
                cue,
            )
        )

    lines = cue.text.splitlines()
    if len(lines) > profile.max_lines:
        issues.append(
            _issue(
                Severity.WARNING,
                "line-count",
                f"Cue has {len(lines)} lines; limit is {profile.max_lines}",
                cue,
            )
        )
    for line_number, line in enumerate(lines, start=1):
        length = _grapheme_count(_visible_text(line))
        if length > profile.max_graphemes_per_line:
            issues.append(
                _issue(
                    Severity.WARNING,
                    "line-length",
                    f"Line {line_number} has {length} graphemes; limit is "
                    f"{profile.max_graphemes_per_line}",
                    cue,
                )
            )

    visible_count = _grapheme_count(_visible_text(cue.text).replace("\n", ""))
    seconds = cue.duration_us / 1_000_000
    characters_per_second = visible_count / seconds
    if characters_per_second > profile.max_characters_per_second:
        issues.append(
            _issue(
                Severity.WARNING,
                "reading-speed",
                f"Reading speed is {characters_per_second:.1f} characters per second; limit is "
                f"{profile.max_characters_per_second:.1f}",
                cue,
            )
        )

    if _uses_persian_script_rules(language):
        for code, message in persian_text_issues(cue):
            severity = Severity.ERROR if code == "fa-bidi-control" else Severity.WARNING
            issues.append(_issue(severity, code, message, cue))
    return issues


def _document_issues(document: TimedDocument) -> list[SubtitleIssue]:
    if not _uses_persian_script_rules(document.language):
        return []
    visible = _visible_text("\n".join(cue.text for cue in document.cues))
    letters = [character for character in visible if character.isalpha()]
    if len(letters) < MINIMUM_DOCUMENT_LETTERS_FOR_SCRIPT_CHECK:
        return []
    persian_script_count = sum(
        PERSIAN_SCRIPT_LETTER.fullmatch(character) is not None for character in letters
    )
    if persian_script_count / len(letters) >= MINIMUM_PERSIAN_SCRIPT_RATIO:
        return []
    return [
        SubtitleIssue(
            severity=Severity.ERROR,
            code="fa-document-script",
            message="Subtitle marked as Persian has too little Persian-script text",
        )
    ]


def _uses_persian_script_rules(language: str) -> bool:
    parts = language.split("-")
    if parts[0] != "fa":
        return False
    script = next((part for part in parts[1:] if len(part) == 4 and part.isalpha()), None)
    return script in {None, "Arab"}


def _visible_text(text: str) -> str:
    return MARKUP.sub("", text)


def _grapheme_count(text: str) -> int:
    return len(regex.findall(r"\X", text))


def _issue(severity: Severity, code: str, message: str, cue: SubtitleCue) -> SubtitleIssue:
    return SubtitleIssue(severity=severity, code=code, message=message, cue_id=cue.id)
