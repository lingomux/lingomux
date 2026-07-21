from pathlib import Path

from lingomux.review import load_review_document


def test_load_review_document_records_revision(tmp_path: Path) -> None:
    subtitle = tmp_path / "film.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )

    loaded = load_review_document(subtitle, language="en")

    assert loaded.path == subtitle
    assert len(loaded.revision) == 64
    assert loaded.document.cues[0].text == "Hello"
