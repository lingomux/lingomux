import json
import math
from collections.abc import Sequence
from typing import assert_type, cast

import pytest
from pydantic import ValidationError

from lingomux.subtitles import (
    LintProfile,
    LintReport,
    Severity,
    SubtitleCue,
    TimedDocument,
    lint_document,
)
from lingomux.subtitles.quality import SubtitleIssue

THRESHOLD_FIELDS = (
    "max_characters_per_second",
    "max_graphemes_per_line",
    "max_lines",
    "min_duration_us",
    "max_duration_us",
    "min_gap_us",
)


def test_lint_report_copies_and_freezes_issues() -> None:
    issue_list = [
        SubtitleIssue(
            severity=Severity.WARNING,
            code="review",
            message="Review this cue",
            cue_id="1",
        )
    ]
    report = LintReport(cue_count=1, issues=issue_list)
    issue_list.clear()

    assert_type(report.issues, Sequence[SubtitleIssue])
    assert len(report.issues) == 1
    with pytest.raises(AttributeError):
        cast(list[SubtitleIssue], report.issues).clear()


def test_lint_report_keeps_json_issues_as_a_list() -> None:
    report = LintReport(
        cue_count=1,
        issues=[
            SubtitleIssue(
                severity=Severity.WARNING,
                code="review",
                message="Review this cue",
                cue_id="1",
            )
        ],
    )

    payload = json.loads(report.model_dump_json())

    assert isinstance(payload["issues"], list)
    assert payload["issues"][0]["code"] == "review"


def test_lint_profile_keeps_default_thresholds() -> None:
    profile = LintProfile()

    assert profile.max_characters_per_second == 20.0
    assert profile.max_graphemes_per_line == 42
    assert profile.max_lines == 2
    assert profile.min_duration_us == 500_000
    assert profile.max_duration_us == 10_000_000
    assert profile.min_gap_us == 80_000


@pytest.mark.parametrize("field", THRESHOLD_FIELDS)
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_lint_profile_rejects_nonfinite_thresholds(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        LintProfile.model_validate({field: value})


@pytest.mark.parametrize("field", THRESHOLD_FIELDS)
def test_lint_profile_rejects_zero_thresholds(field: str) -> None:
    with pytest.raises(ValidationError):
        LintProfile(**{field: 0})


@pytest.mark.parametrize("field", THRESHOLD_FIELDS)
def test_lint_profile_rejects_negative_thresholds(field: str) -> None:
    with pytest.raises(ValidationError):
        LintProfile(**{field: -1})


def test_lint_profile_rejects_reversed_duration_range() -> None:
    with pytest.raises(ValidationError, match="minimum cue duration cannot exceed maximum"):
        LintProfile(min_duration_us=2_000_000, max_duration_us=1_000_000)


def test_lint_profile_accepts_custom_thresholds() -> None:
    profile = LintProfile(
        max_characters_per_second=15.5,
        max_graphemes_per_line=36,
        max_lines=3,
        min_duration_us=400_000,
        max_duration_us=8_000_000,
        min_gap_us=100_000,
    )

    assert profile.model_dump() == {
        "max_characters_per_second": 15.5,
        "max_graphemes_per_line": 36,
        "max_lines": 3,
        "min_duration_us": 400_000,
        "max_duration_us": 8_000_000,
        "min_gap_us": 100_000,
    }


def test_empty_subtitle_is_a_blocking_error() -> None:
    report = lint_document(TimedDocument(language="en"))

    assert report.error_count == 1
    assert report.issues[0].code == "empty-document"


def test_duration_messages_use_the_active_profile() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="short", start_us=0, end_us=600_000, text="Short"),
            SubtitleCue(id="long", start_us=1_000_000, end_us=4_000_000, text="Long"),
        ],
    )

    report = lint_document(
        document,
        profile=LintProfile(min_duration_us=750_000, max_duration_us=2_500_000),
    )

    messages = {issue.code: issue.message for issue in report.issues}
    assert messages["short-duration"] == "Cue is shorter than 750 ms"
    assert messages["long-duration"] == "Cue is longer than 2.5 seconds"


def test_report_overlap_and_reading_speed() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="A short cue."),
            SubtitleCue(
                id="2",
                start_us=900_000,
                end_us=1_500_000,
                text="This line contains enough text to exceed the reading speed limit.",
            ),
        ],
    )

    report = lint_document(document)
    codes = {issue.code for issue in report.issues}

    assert "cue-overlap" in codes
    assert "reading-speed" in codes
    assert report.error_count == 1


def test_report_persian_controls_as_error() -> None:
    document = TimedDocument(
        language="fa",
        cues=[SubtitleCue(id="1", start_us=0, end_us=2_000_000, text="سلام\u202e دنیا")],
    )

    report = lint_document(document)

    assert report.error_count == 1
    assert report.issues[0].code == "fa-bidi-control"


def test_clean_persian_cues_pass() -> None:
    document = TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=2_000_000, text="سلام دنیا"),
            SubtitleCue(id="2", start_us=2_100_000, end_us=4_000_000, text="حالت چطوره؟"),
        ],
    )

    report = lint_document(document)

    assert report.issues == ()


def test_wrong_script_is_a_blocking_document_error() -> None:
    document = TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=3_000_000,
                text="This is still English.",
            )
        ],
    )

    report = lint_document(document)

    assert "fa-document-script" in {issue.code for issue in report.issues}
    assert report.error_count == 1


def test_persian_document_allows_an_english_name() -> None:
    document = TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=2_000_000, text="John Smith"),
            SubtitleCue(id="2", start_us=2_100_000, end_us=4_000_000, text="منتظر ما بمان."),
        ],
    )

    report = lint_document(document)

    assert report.error_count == 0
    assert "fa-script" in {issue.code for issue in report.issues}


def test_persian_latin_transliteration_skips_arabic_script_rules() -> None:
    document = TimedDocument(
        language="fa-Latn",
        cues=[
            SubtitleCue(
                id="1",
                start_us=0,
                end_us=3_000_000,
                text="In zirnevis be Farsi ast.",
            )
        ],
    )

    report = lint_document(document)

    assert report.error_count == 0
    assert "fa-script" not in {issue.code for issue in report.issues}
