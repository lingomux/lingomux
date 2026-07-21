from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.subtitles import assess_subtitle_fit


def _write_srt(path: Path, *, start: str = "00:00:01,000", end: str = "00:00:03,000") -> None:
    path.write_text(
        f"1\n{start} --> {end}\nHello\n",
        encoding="utf-8",
    )


def test_assess_subtitle_fit_reports_timeline_evidence(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.en.srt"
    _write_srt(subtitle)

    result = assess_subtitle_fit(
        subtitle,
        language="en",
        media_duration_seconds=100.0,
    )

    assert result.cue_count == 1
    assert result.first_cue_seconds == 1.0
    assert result.last_cue_seconds == 3.0
    assert result.span_seconds == 2.0
    assert result.end_position_ratio == 0.03
    assert result.overflow_seconds == 0
    assert result.allowed_overflow_seconds == 10.0


def test_assess_subtitle_fit_rejects_a_clear_cut_mismatch(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.en.srt"
    _write_srt(subtitle, start="00:01:58,000", end="00:02:00,000")

    with pytest.raises(InvalidInputError, match="20.0 seconds after the media"):
        assess_subtitle_fit(
            subtitle,
            language="en",
            media_duration_seconds=100.0,
        )


def test_assess_subtitle_fit_rejects_blocking_lint_issues(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.en.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nOne\n\n2\n00:00:02,000 --> 00:00:04,000\nTwo\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidInputError, match="cue-overlap"):
        assess_subtitle_fit(
            subtitle,
            language="en",
            media_duration_seconds=None,
        )


def test_assess_subtitle_fit_checks_declared_script(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.fa.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nThis is not Persian subtitle text\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidInputError, match="fa-document-script"):
        assess_subtitle_fit(
            subtitle,
            language="fa",
            media_duration_seconds=100.0,
        )
