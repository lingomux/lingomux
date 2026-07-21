import pytest

from lingomux.transcription.benchmark import measure_word_error


def test_word_error_report_counts_edit_types() -> None:
    report = measure_word_error(
        "the quick brown fox jumps over the dog",
        "the fast brown fox jumped over a lazy dog",
    )

    assert report.reference_word_count == 8
    assert report.hypothesis_word_count == 9
    assert report.substitutions == 3
    assert report.insertions == 1
    assert report.deletions == 0
    assert report.word_error_rate == pytest.approx(0.5)


def test_word_error_normalizes_case_and_punctuation() -> None:
    report = measure_word_error("Hello, WORLD!", "hello world")

    assert report.word_error_rate == 0


def test_word_error_handles_empty_reference() -> None:
    report = measure_word_error("", "unexpected words")

    assert report.insertions == 2
    assert report.word_error_rate == 2
