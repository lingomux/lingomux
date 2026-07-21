import pytest

from lingomux.transcription.benchmark import measure_word_boundaries, measure_word_error
from lingomux.transcription.evidence import WordTiming, WordTimingStatus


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


def timed_word(text: str, start_us: int, end_us: int) -> WordTiming:
    return WordTiming(
        text=text,
        start_us=start_us,
        end_us=end_us,
        status=WordTimingStatus.ALIGNED,
    )


def test_word_boundary_report_measures_start_and_end() -> None:
    report = measure_word_boundaries(
        (timed_word("hello", 0, 400_000), timed_word("world", 500_000, 900_000)),
        (timed_word("hello", 50_000, 450_000), timed_word("world", 600_000, 1_000_000)),
    )

    assert report.matched_word_count == 2
    assert report.unmatched_word_count == 0
    assert report.median_error_us == 75_000
    assert report.p95_error_us == 100_000
    assert report.worst_error_us == 100_000


def test_word_boundary_report_counts_untimed_words() -> None:
    report = measure_word_boundaries(
        (timed_word("hello", 0, 400_000),),
        (WordTiming(text="hello", status=WordTimingStatus.UNKNOWN),),
    )

    assert report.matched_word_count == 0
    assert report.unmatched_word_count == 1


def test_transcription_package_exports_benchmark_metrics() -> None:
    from lingomux import transcription

    assert transcription.measure_word_error is measure_word_error
    assert transcription.measure_word_boundaries is measure_word_boundaries
    assert "WordErrorReport" in transcription.__all__
    assert "WordBoundaryReport" in transcription.__all__
