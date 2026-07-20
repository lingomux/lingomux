from __future__ import annotations

import re
from enum import StrEnum

import regex
from pydantic import BaseModel, ConfigDict

from lingomux.subtitles.models import SubtitleCue, TimedDocument
from lingomux.subtitles.persian import persian_text_issues

MARKUP = re.compile(r"<[^>]+>|\{[^}]+\}")


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class SubtitleIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: Severity
    code: str
    message: str
    cue_id: str | None = None


class LintProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_characters_per_second: float = 20.0
    max_graphemes_per_line: int = 42
    max_lines: int = 2
    min_duration_us: int = 500_000
    max_duration_us: int = 10_000_000
    min_gap_us: int = 80_000


class LintReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cue_count: int
    issues: list[SubtitleIssue] = []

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
    return LintReport(cue_count=len(document.cues), issues=issues)


def _cue_issues(cue: SubtitleCue, profile: LintProfile, language: str) -> list[SubtitleIssue]:
    issues: list[SubtitleIssue] = []
    if cue.duration_us < profile.min_duration_us:
        issues.append(_issue(Severity.WARNING, "short-duration", "Cue is shorter than 500 ms", cue))
    if cue.duration_us > profile.max_duration_us:
        issues.append(
            _issue(Severity.WARNING, "long-duration", "Cue is longer than 10 seconds", cue)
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

    if language.split("-", maxsplit=1)[0] == "fa":
        for code, message in persian_text_issues(cue):
            severity = Severity.ERROR if code == "fa-bidi-control" else Severity.WARNING
            issues.append(_issue(severity, code, message, cue))
    return issues


def _visible_text(text: str) -> str:
    return MARKUP.sub("", text)


def _grapheme_count(text: str) -> int:
    return len(regex.findall(r"\X", text))


def _issue(severity: Severity, code: str, message: str, cue: SubtitleCue) -> SubtitleIssue:
    return SubtitleIssue(severity=severity, code=code, message=message, cue_id=cue.id)
