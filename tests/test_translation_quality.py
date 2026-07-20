from lingomux.subtitles import SubtitleCue, TimedDocument
from lingomux.translation import check_translation_integrity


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

    assert report.issues == []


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
