from __future__ import annotations

import math
import statistics
from collections import Counter
from difflib import SequenceMatcher

import regex
from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError
from lingomux.subtitles import SubtitleCue, TimedDocument


class AlignmentReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: str
    scale: float
    offset_us: int
    anchor_count: int
    coverage: float
    median_residual_us: int
    p95_residual_us: int
    dropped_cue_count: int = 0
    clipped_cue_count: int = 0
    sampled_anchors: tuple[AlignmentAnchor, ...] = ()


class AlignmentAnchor(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_cue_id: str
    reference_cue_id: str
    candidate_time_us: int
    reference_time_us: int


def align_to_reference(
    reference: TimedDocument,
    candidate: TimedDocument,
    *,
    minimum_anchors: int = 3,
    minimum_coverage: float = 0.1,
    maximum_p95_residual_us: int = 750_000,
    minimum_scale: float = 0.95,
    maximum_scale: float = 1.05,
) -> tuple[TimedDocument, AlignmentReport]:
    if not math.isfinite(minimum_coverage) or not 0.0 <= minimum_coverage <= 1.0:
        raise InvalidInputError("Minimum coverage must be a finite number from 0 to 1")
    if (
        not math.isfinite(minimum_scale)
        or not math.isfinite(maximum_scale)
        or minimum_scale <= 0
        or maximum_scale < minimum_scale
    ):
        raise InvalidInputError("Alignment scale bounds must be finite, positive, and ordered")
    if minimum_anchors < 2:
        raise InvalidInputError("Minimum anchors must be at least 2")
    if maximum_p95_residual_us < 0:
        raise InvalidInputError("Maximum residual cannot be negative")
    anchors = _text_anchors(reference, candidate)
    coverage = len(anchors) / max(len(reference.cues), len(candidate.cues), 1)
    if len(anchors) < minimum_anchors:
        raise InvalidInputError(
            f"Only {len(anchors)} text anchors matched; at least {minimum_anchors} are required"
        )
    if coverage < minimum_coverage:
        raise InvalidInputError(
            f"Text-anchor coverage is {coverage:.1%}; at least {minimum_coverage:.1%} is required"
        )

    sampled = _sample_anchors(anchors, maximum=200)
    scale = _median_scale(sampled)
    if not minimum_scale <= scale <= maximum_scale:
        raise InvalidInputError(
            f"Estimated timing scale {scale:.6f} is outside {minimum_scale:.3f} to "
            f"{maximum_scale:.3f}"
        )
    offsets = [anchor.reference_time_us - scale * anchor.candidate_time_us for anchor in anchors]
    offset = statistics.median(offsets)
    residuals = sorted(
        abs(anchor.reference_time_us - (scale * anchor.candidate_time_us + offset))
        for anchor in anchors
    )
    median_residual = int(round(statistics.median(residuals)))
    p95_residual = int(round(residuals[min(len(residuals) - 1, int(len(residuals) * 0.95))]))
    if p95_residual > maximum_p95_residual_us:
        raise InvalidInputError(
            f"Anchor p95 residual is {p95_residual / 1_000:.0f} ms; limit is "
            f"{maximum_p95_residual_us / 1_000:.0f} ms"
        )

    transformed: list[SubtitleCue] = []
    dropped_cue_count = 0
    clipped_cue_count = 0
    for cue in candidate.cues:
        aligned_cue, clipped = _transform_cue(cue, scale, offset)
        if aligned_cue is None:
            dropped_cue_count += 1
            continue
        transformed.append(aligned_cue)
        clipped_cue_count += int(clipped)
    aligned = TimedDocument(language=candidate.language, cues=transformed)
    report = AlignmentReport(
        mode="offset" if abs(scale - 1.0) < 0.0001 else "affine",
        scale=scale,
        offset_us=int(round(offset)),
        anchor_count=len(anchors),
        coverage=coverage,
        median_residual_us=median_residual,
        p95_residual_us=p95_residual,
        dropped_cue_count=dropped_cue_count,
        clipped_cue_count=clipped_cue_count,
        sampled_anchors=tuple(sampled),
    )
    return aligned, report


def _text_anchors(
    reference: TimedDocument,
    candidate: TimedDocument,
) -> list[AlignmentAnchor]:
    reference_text = [_normalized_text(cue.text) for cue in reference.cues]
    candidate_text = [_normalized_text(cue.text) for cue in candidate.cues]
    reference_counts = Counter(reference_text)
    candidate_counts = Counter(candidate_text)
    matcher = SequenceMatcher(a=candidate_text, b=reference_text, autojunk=False)
    anchors: list[AlignmentAnchor] = []
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            candidate_cue = candidate.cues[block.a + offset]
            reference_cue = reference.cues[block.b + offset]
            text = candidate_text[block.a + offset]
            if text and reference_counts[text] == 1 and candidate_counts[text] == 1:
                anchors.append(
                    AlignmentAnchor(
                        candidate_cue_id=candidate_cue.id,
                        reference_cue_id=reference_cue.id,
                        candidate_time_us=_midpoint(candidate_cue),
                        reference_time_us=_midpoint(reference_cue),
                    )
                )
    return anchors


def _normalized_text(text: str) -> str:
    return " ".join(regex.findall(r"[\p{L}\p{N}]+", text.casefold()))


def _midpoint(cue: SubtitleCue) -> int:
    return (cue.start_us + cue.end_us) // 2


def _sample_anchors(
    anchors: list[AlignmentAnchor],
    *,
    maximum: int,
) -> list[AlignmentAnchor]:
    if len(anchors) <= maximum:
        return anchors
    return [anchors[index * (len(anchors) - 1) // (maximum - 1)] for index in range(maximum)]


def _median_scale(anchors: list[AlignmentAnchor]) -> float:
    slopes: list[float] = []
    for index, first in enumerate(anchors):
        for second in anchors[index + 1 :]:
            candidate_delta = second.candidate_time_us - first.candidate_time_us
            if candidate_delta >= 1_000_000:
                slopes.append(
                    (second.reference_time_us - first.reference_time_us) / candidate_delta
                )
    return statistics.median(slopes) if slopes else 1.0


def _transform_cue(
    cue: SubtitleCue,
    scale: float,
    offset: float,
) -> tuple[SubtitleCue | None, bool]:
    exact_start = cue.start_us * scale + offset
    exact_end = cue.end_us * scale + offset
    raw_start = int(round(exact_start / 1_000)) * 1_000
    raw_end = int(round(exact_end / 1_000)) * 1_000
    if exact_end <= 0:
        return None, False
    start = max(0, raw_start)
    end = max(start + 1_000, raw_end)
    return cue.model_copy(update={"start_us": start, "end_us": end}), exact_start < 0
