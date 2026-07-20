import json
from typing import cast

import pytest

from lingomux.subtitles import Severity, SubtitleCue, TimedDocument
from lingomux.translation import (
    TranslationIssue,
    TranslationQualityReport,
    check_translation_integrity,
)


def document(language: str, texts: list[str]) -> TimedDocument:
    return TimedDocument(
        language=language,
        cues=[
            SubtitleCue(
                id=str(index),
                start_us=(index - 1) * 2_000_000,
                end_us=index * 2_000_000,
                text=text,
            )
            for index, text in enumerate(texts, start=1)
        ],
    )


def test_accepts_equivalent_digits_and_glossary_value() -> None:
    source = document("en", ["Captain, wait 12.5 seconds."])
    target = document("fa", ["کاپیتان، ۱۲٫۵ ثانیه صبر کن."])

    report = check_translation_integrity(
        source,
        target,
        glossary={"Captain": "کاپیتان"},
    )

    assert report.issues == ()


def test_translation_quality_report_freezes_issues_and_keeps_json_shape() -> None:
    issue_list = [
        TranslationIssue(
            severity=Severity.WARNING,
            code="translation-review",
            message="Review this cue",
            cue_id="1",
        )
    ]
    report = TranslationQualityReport(cue_count=1, issues=issue_list)
    issue_list.clear()

    assert len(report.issues) == 1
    with pytest.raises(AttributeError):
        cast(list[TranslationIssue], report.issues).append(report.issues[0])

    payload = json.loads(report.model_dump_json())
    assert isinstance(payload["issues"], list)
    assert payload["issues"][0]["code"] == "translation-review"


def test_blocks_number_and_glossary_loss() -> None:
    source = document("en", ["Captain, take platform 12."])
    target = document("fa", ["به سکو برو."])

    report = check_translation_integrity(
        source,
        target,
        glossary={"Captain": "کاپیتان"},
    )
    codes = {issue.code for issue in report.issues}

    assert codes == {"translation-number-change", "translation-glossary-miss"}
    assert report.error_count == 2


def test_reports_unchanged_and_repeated_output() -> None:
    source = document("en", ["First line", "Second line", "Third line", "Keep this"])
    target = document("fa", ["یکسان", "یکسان", "یکسان", "Keep this"])

    report = check_translation_integrity(source, target)
    codes = {issue.code for issue in report.issues}

    assert "translation-repeated-output" in codes
    assert "translation-unchanged" in codes
    assert report.warning_count == 2


def test_blocks_timing_order_and_cue_set_changes() -> None:
    source = document("en", ["One", "Two"])
    reordered = TimedDocument(language="fa", cues=list(reversed(source.cues)))
    missing = TimedDocument(language="fa", cues=[source.cues[0]])

    reordered_report = check_translation_integrity(source, reordered)
    missing_report = check_translation_integrity(source, missing)

    assert "translation-cue-order" in {issue.code for issue in reordered_report.issues}
    assert reordered_report.error_count == 1
    assert "translation-missing-cue" in {issue.code for issue in missing_report.issues}


def test_blocks_a_changed_number_sign() -> None:
    report = check_translation_integrity(
        document("en", ["The temperature is -12 degrees."]),
        document("fa", ["دما ۱۲ درجه است."]),
    )

    assert {issue.code for issue in report.issues} == {"translation-number-change"}


def test_blocks_a_decimal_split_into_two_numbers() -> None:
    report = check_translation_integrity(
        document("en", ["Wait 12.5 seconds."]),
        document("fa", ["۱۲ ۵ ثانیه صبر کن."]),
    )

    assert {issue.code for issue in report.issues} == {"translation-number-change"}


def test_accepts_localized_grouping_and_decimal_marks() -> None:
    report = check_translation_integrity(
        document("en", ["Progress is 1,234.50%."]),
        document("fa", ["پیشرفت ۱٬۲۳۴٫۵۰٪ است."]),
    )

    assert report.error_count == 0


def test_accepts_grouped_and_ungrouped_integer_equivalence() -> None:
    report = check_translation_integrity(
        document("en", ["There are 1,000 entries."]),
        document("fa", ["۱۰۰۰ ورودی وجود دارد."]),
    )

    assert report.error_count == 0


def test_blocks_omitted_inline_markup() -> None:
    report = check_translation_integrity(
        document("en", ["<i>Do not move.</i>"]),
        document("fa", ["حرکت نکن."]),
    )

    assert "translation-markup-change" in {issue.code for issue in report.issues}


def test_blocks_punctuation_only_translation() -> None:
    report = check_translation_integrity(
        document("en", ["This is a complete sentence."]),
        document("fa", ["..."]),
    )

    assert "translation-empty-content" in {issue.code for issue in report.issues}
    assert report.error_count == 1


def test_blocks_extreme_translation_collapse() -> None:
    report = check_translation_integrity(
        document(
            "en",
            ["Leave the station immediately and wait beside the northern emergency exit."],
        ),
        document("de", ["X"]),
    )

    assert "translation-content-collapse" in {issue.code for issue in report.issues}
    assert report.error_count == 1


def test_accepts_concise_translation_with_meaningful_content() -> None:
    report = check_translation_integrity(
        document("en", ["Please leave immediately because this area is no longer safe."]),
        document("de", ["Verlassen Sie sofort diesen Bereich."]),
    )

    assert "translation-content-collapse" not in {issue.code for issue in report.issues}


def test_accepts_preserved_inline_markup() -> None:
    report = check_translation_integrity(
        document("en", ["<i>Do not move.</i> {\\an8}Now."]),
        document("fa", ["<i>حرکت نکن.</i> {\\an8}حالا."]),
    )

    assert report.error_count == 0


def test_uppercase_glossary_term_does_not_match_lowercase_word() -> None:
    report = check_translation_integrity(
        document("en", ["Tell us when to leave."]),
        document("fa", ["به ما بگو چه وقت برویم."]),
        glossary={"US": "ایالات متحده"},
    )

    assert "translation-glossary-miss" not in {issue.code for issue in report.issues}
