from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.review import ReviewSaveRequest, load_review_document, save_review_document
from lingomux.subtitles import SubtitleCue, TimedDocument


def test_load_review_document_records_revision(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )

    loaded = load_review_document(subtitle, language="en")

    assert loaded.path == subtitle
    assert len(loaded.revision) == 64
    assert loaded.direction == "ltr"
    assert loaded.document.cues[0].text == "Hello"


@pytest.mark.parametrize(
    ("language", "direction"),
    [
        ("fa", "rtl"),
        ("ar", "rtl"),
        ("he", "rtl"),
        ("az-Arab", "rtl"),
        ("fa-Latn", "ltr"),
        ("en", "ltr"),
    ],
)
def test_load_review_document_sets_language_direction(
    tmp_path: Path,
    language: str,
    direction: str,
) -> None:
    subtitle = tmp_path / "film.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nسلام IMDb 2026.\n",
        encoding="utf-8",
    )

    loaded = load_review_document(subtitle, language=language)

    assert loaded.direction == direction
    assert loaded.document.cues[0].text == "سلام IMDb 2026."


def test_save_review_document_requires_current_revision(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )
    loaded = load_review_document(subtitle, language="en")
    changed = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=1_000_000, end_us=2_000_000, text="Changed")],
    )
    saved = save_review_document(
        subtitle,
        ReviewSaveRequest(revision=loaded.revision, document=changed),
    )

    assert saved.revision != loaded.revision
    assert load_review_document(subtitle, language="en").document.cues[0].text == "Changed"

    with pytest.raises(InvalidInputError, match="changed on disk"):
        save_review_document(
            subtitle,
            ReviewSaveRequest(revision=loaded.revision, document=changed),
        )
