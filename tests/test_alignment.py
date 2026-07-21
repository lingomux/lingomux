import math

import pytest

from lingomux.alignment import align_to_reference
from lingomux.errors import InvalidInputError
from lingomux.subtitles import SubtitleCue, TimedDocument


def document(starts: list[int], texts: list[str]) -> TimedDocument:
    return TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id=str(index + 1),
                start_us=start,
                end_us=start + 1_000_000,
                text=text,
            )
            for index, (start, text) in enumerate(zip(starts, texts, strict=True))
        ],
    )


def test_align_global_offset() -> None:
    texts = ["First line", "Second line", "Third line", "Fourth line"]
    reference = document([10_000_000, 20_000_000, 30_000_000, 40_000_000], texts)
    candidate = document([8_000_000, 18_000_000, 28_000_000, 38_000_000], texts)

    aligned, report = align_to_reference(reference, candidate)

    assert report.mode == "offset"
    assert report.offset_us == 2_000_000
    assert [cue.start_us for cue in aligned.cues] == [
        10_000_000,
        20_000_000,
        30_000_000,
        40_000_000,
    ]
    assert [anchor.candidate_cue_id for anchor in report.sampled_anchors] == [
        "1",
        "2",
        "3",
        "4",
    ]
    assert report.sampled_anchors[0].candidate_time_us == 8_500_000
    assert report.sampled_anchors[0].reference_time_us == 10_500_000


def test_align_timing_scale() -> None:
    texts = ["First line", "Second line", "Third line", "Fourth line"]
    candidate_starts = [10_000_000, 20_000_000, 30_000_000, 40_000_000]
    reference_starts = [10_400_000, 20_800_000, 31_200_000, 41_600_000]

    _, report = align_to_reference(
        document(reference_starts, texts),
        document(candidate_starts, texts),
    )

    assert report.mode == "affine"
    assert math.isclose(report.scale, 1.04)
    assert report.p95_residual_us == 0


def test_reject_weak_text_match() -> None:
    reference = document([1_000_000, 2_000_000, 3_000_000], ["One", "Two", "Three"])
    candidate = document([1_000_000, 2_000_000, 3_000_000], ["A", "B", "C"])

    with pytest.raises(InvalidInputError, match="text anchors"):
        align_to_reference(reference, candidate)


@pytest.mark.parametrize(
    "minimum_coverage",
    [float("nan"), float("inf"), float("-inf"), -0.1, 1.1],
)
def test_reject_invalid_minimum_coverage(minimum_coverage: float) -> None:
    empty = TimedDocument(language="en")

    with pytest.raises(InvalidInputError, match="finite number from 0 to 1"):
        align_to_reference(empty, empty, minimum_coverage=minimum_coverage)


@pytest.mark.parametrize(
    ("minimum_scale", "maximum_scale"),
    [
        (float("nan"), 1.05),
        (0.95, float("inf")),
        (0.0, 1.05),
        (1.05, 0.95),
    ],
)
def test_reject_invalid_scale_bounds(minimum_scale: float, maximum_scale: float) -> None:
    empty = TimedDocument(language="en")

    with pytest.raises(InvalidInputError, match="finite, positive, and ordered"):
        align_to_reference(
            empty,
            empty,
            minimum_scale=minimum_scale,
            maximum_scale=maximum_scale,
        )


@pytest.mark.parametrize("minimum_anchors", [0, 1])
def test_reject_too_few_required_anchors(minimum_anchors: int) -> None:
    empty = TimedDocument(language="en")

    with pytest.raises(InvalidInputError, match="at least 2"):
        align_to_reference(empty, empty, minimum_anchors=minimum_anchors)


def test_reject_negative_residual_limit() -> None:
    empty = TimedDocument(language="en")

    with pytest.raises(InvalidInputError, match="cannot be negative"):
        align_to_reference(empty, empty, maximum_p95_residual_us=-1)


def test_drop_cues_shifted_entirely_before_media_start() -> None:
    reference = document(
        [10_000_000, 20_000_000, 30_000_000],
        ["First match", "Second match", "Third match"],
    )
    candidate = document(
        [1_000_000, 2_000_000, 20_000_000, 30_000_000, 40_000_000],
        ["Extra one", "Extra two", "First match", "Second match", "Third match"],
    )

    aligned, report = align_to_reference(reference, candidate)

    assert [cue.text for cue in aligned.cues] == ["First match", "Second match", "Third match"]
    assert [cue.start_us for cue in aligned.cues] == [10_000_000, 20_000_000, 30_000_000]
    assert report.dropped_cue_count == 2
    assert report.clipped_cue_count == 0


def test_clip_a_cue_that_crosses_media_start() -> None:
    reference = document(
        [10_000_000, 20_000_000, 30_000_000],
        ["First match", "Second match", "Third match"],
    )
    candidate = document(
        [9_500_000, 20_000_000, 30_000_000, 40_000_000],
        ["Opening line", "First match", "Second match", "Third match"],
    )

    aligned, report = align_to_reference(reference, candidate)

    assert aligned.cues[0].start_us == 0
    assert aligned.cues[0].end_us == 500_000
    assert report.dropped_cue_count == 0
    assert report.clipped_cue_count == 1


def test_affine_alignment_returns_millisecond_timestamps() -> None:
    texts = ["First", "Second", "Third", "Fourth"]
    reference = document([10_000_000, 20_002_000, 30_004_000, 40_006_000], texts)
    candidate = document([10_000_000, 20_000_000, 30_000_000, 40_000_000], texts)

    aligned, report = align_to_reference(reference, candidate)

    assert report.mode == "affine"
    assert all(cue.start_us % 1_000 == 0 for cue in aligned.cues)
    assert all(cue.end_us % 1_000 == 0 for cue in aligned.cues)


def test_repeated_dialogue_cannot_prove_an_offset() -> None:
    reference = document(
        [100_000_000, 110_000_000, 120_000_000],
        ["Yes", "Yes", "Yes"],
    )
    candidate = document(
        [90_000_000, 100_000_000, 110_000_000, 120_000_000],
        ["Yes", "Yes", "Yes", "Yes"],
    )

    with pytest.raises(InvalidInputError, match="text anchors"):
        align_to_reference(reference, candidate)


def test_unique_dialogue_anchors_ignore_a_repeated_line() -> None:
    reference = document(
        [10_000_000, 20_000_000, 30_000_000, 40_000_000],
        ["Yes", "First unique line", "Second unique line", "Third unique line"],
    )
    candidate = document(
        [5_000_000, 10_000_000, 20_000_000, 30_000_000, 40_000_000],
        ["Yes", "Yes", "First unique line", "Second unique line", "Third unique line"],
    )

    aligned, report = align_to_reference(reference, candidate)

    assert report.offset_us == 0
    assert [cue.start_us for cue in aligned.cues[-3:]] == [
        20_000_000,
        30_000_000,
        40_000_000,
    ]


def test_alignment_report_bounds_sampled_anchors() -> None:
    starts = [index * 2_000_000 for index in range(250)]
    texts = [f"Unique line {index}" for index in range(250)]

    _, report = align_to_reference(
        document(starts, texts),
        document(starts, texts),
    )

    assert len(report.sampled_anchors) == 200
    assert report.sampled_anchors[0].candidate_cue_id == "1"
    assert report.sampled_anchors[-1].candidate_cue_id == "250"
    assert "text" not in report.sampled_anchors[0].model_dump()
