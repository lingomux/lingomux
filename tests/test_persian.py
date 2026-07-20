from lingomux.subtitles import SubtitleCue
from lingomux.subtitles.persian import normalize_persian, persian_text_issues


def test_normalize_persian_codepoints_and_joiners() -> None:
    source = "مي روم ـ كجا\u200d"

    assert normalize_persian(source) == "می روم  کجا"


def test_report_persian_codepoint_variants() -> None:
    cue = SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="مي روم كجا")

    codes = {code for code, _ in persian_text_issues(cue)}

    assert "fa-arabic-codepoint" in codes


def test_report_suspicious_zwnj_placement() -> None:
    cue = SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="می \u200c روم")

    codes = {code for code, _ in persian_text_issues(cue)}

    assert "fa-zwnj-placement" in codes
