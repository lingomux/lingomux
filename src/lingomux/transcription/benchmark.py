from __future__ import annotations

import statistics

import regex
from pydantic import BaseModel, ConfigDict, Field

from lingomux.transcription.evidence import WordTiming


class WordErrorReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reference_word_count: int = Field(ge=0)
    hypothesis_word_count: int = Field(ge=0)
    substitutions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    insertions: int = Field(ge=0)
    word_error_rate: float = Field(ge=0, allow_inf_nan=False)


class WordBoundaryReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    matched_word_count: int = Field(ge=0)
    unmatched_word_count: int = Field(ge=0)
    median_error_us: int = Field(ge=0)
    p95_error_us: int = Field(ge=0)
    worst_error_us: int = Field(ge=0)


def measure_word_error(reference: str, hypothesis: str) -> WordErrorReport:
    reference_words = _words(reference)
    hypothesis_words = _words(hypothesis)
    substitutions, deletions, insertions = _edit_counts(reference_words, hypothesis_words)
    errors = substitutions + deletions + insertions
    denominator = max(len(reference_words), 1)
    return WordErrorReport(
        reference_word_count=len(reference_words),
        hypothesis_word_count=len(hypothesis_words),
        substitutions=substitutions,
        deletions=deletions,
        insertions=insertions,
        word_error_rate=errors / denominator,
    )


def measure_word_boundaries(
    reference: tuple[WordTiming, ...],
    hypothesis: tuple[WordTiming, ...],
) -> WordBoundaryReport:
    errors: list[int] = []
    matched = 0
    unmatched = abs(len(reference) - len(hypothesis))
    for expected, actual in zip(reference, hypothesis, strict=False):
        if (
            expected.text.casefold() != actual.text.casefold()
            or expected.start_us is None
            or expected.end_us is None
            or actual.start_us is None
            or actual.end_us is None
        ):
            unmatched += 1
            continue
        matched += 1
        errors.extend(
            (
                abs(expected.start_us - actual.start_us),
                abs(expected.end_us - actual.end_us),
            )
        )
    ordered = sorted(errors)
    return WordBoundaryReport(
        matched_word_count=matched,
        unmatched_word_count=unmatched,
        median_error_us=int(statistics.median(ordered)) if ordered else 0,
        p95_error_us=ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] if ordered else 0,
        worst_error_us=ordered[-1] if ordered else 0,
    )


def _words(value: str) -> tuple[str, ...]:
    return tuple(regex.findall(r"[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)?", value.casefold()))


def _edit_counts(reference: tuple[str, ...], hypothesis: tuple[str, ...]) -> tuple[int, int, int]:
    rows: list[list[tuple[int, int, int]]] = [
        [(0, 0, index) for index in range(len(hypothesis) + 1)]
    ]
    for reference_index, reference_word in enumerate(reference, start=1):
        row: list[tuple[int, int, int]] = [(0, reference_index, 0)]
        for hypothesis_index, hypothesis_word in enumerate(hypothesis, start=1):
            if reference_word == hypothesis_word:
                row.append(rows[-1][hypothesis_index - 1])
                continue
            substitute = _increment(rows[-1][hypothesis_index - 1], position=0)
            delete = _increment(rows[-1][hypothesis_index], position=1)
            insert = _increment(row[hypothesis_index - 1], position=2)
            row.append(min((substitute, delete, insert), key=lambda counts: (sum(counts), counts)))
        rows.append(row)
    return rows[-1][-1]


def _increment(counts: tuple[int, int, int], *, position: int) -> tuple[int, int, int]:
    updated = list(counts)
    updated[position] += 1
    return updated[0], updated[1], updated[2]
