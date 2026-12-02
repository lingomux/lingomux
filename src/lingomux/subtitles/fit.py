from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import InvalidInputError
from lingomux.stage_journal import StageJournal, StageRecordCallback
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageKind,
    StageRecord,
    StageResource,
    StageResourceKind,
    failure_from_exception,
)
from lingomux.subtitles.io import read_subtitle
from lingomux.subtitles.quality import lint_document


class SubtitleMediaFit(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cue_count: int = Field(gt=0)
    first_cue_seconds: float = Field(ge=0)
    last_cue_seconds: float = Field(gt=0)
    span_seconds: float = Field(gt=0)
    media_duration_seconds: float | None = Field(default=None, gt=0)
    end_position_ratio: float | None = Field(default=None, ge=0)
    overflow_seconds: float = Field(ge=0)
    allowed_overflow_seconds: float = Field(ge=0)
    lint_warning_count: int = Field(ge=0)
    stages: tuple[StageRecord, ...] = ()


def assess_subtitle_fit(
    subtitle: Path,
    *,
    language: str,
    media_duration_seconds: float | None,
    stage_callback: StageRecordCallback | None = None,
) -> SubtitleMediaFit:
    """Parse a subtitle and reject evidence of an unusable media match."""
    journal = StageJournal(stage_callback)
    subtitle_resource = StageResource(
        resource_id="source-subtitle",
        role="source-subtitle",
        kind=StageResourceKind.SUBTITLE,
    )
    journal.start(StageKind.LINT, inputs=[subtitle_resource])
    try:
        source = subtitle.resolve()
        document = read_subtitle(source, language=language)
        lint = lint_document(document)
        if lint.error_count:
            first_error = next(issue for issue in lint.issues if issue.severity == "error")
            raise InvalidInputError(
                f"Subtitle has {lint.error_count} blocking issue(s); first is "
                f"{first_error.code}: {first_error.message}"
            )
        if not document.cues:
            raise InvalidInputError("Subtitle contains no cues")
    except Exception as error:
        journal.fail(failure_from_exception(error))
        raise
    journal.complete(
        evidence=[
            StageEvidence(
                code="subtitle-lint",
                source="subtitle lint",
                summary="Subtitle passed blocking checks before media fit assessment",
                resource_id="source-subtitle",
                values=[
                    StageEvidenceValue(
                        name="cue-count",
                        value=len(document.cues),
                        unit="cues",
                    ),
                    StageEvidenceValue(
                        name="warning-count",
                        value=lint.warning_count,
                        unit="warnings",
                    ),
                ],
            )
        ]
    )

    journal.start(StageKind.FIT, inputs=[subtitle_resource])
    try:
        first_cue_seconds = document.cues[0].start_us / 1_000_000
        last_cue_seconds = document.duration_us / 1_000_000
        span_seconds = last_cue_seconds - first_cue_seconds
        duration = (
            media_duration_seconds
            if media_duration_seconds is not None and media_duration_seconds > 0
            else None
        )
        allowed_overflow = _allowed_timeline_overflow(duration)
        overflow = max(0.0, last_cue_seconds - duration) if duration is not None else 0.0
        if overflow > allowed_overflow:
            raise InvalidInputError(
                f"Subtitle ends {overflow:.1f} seconds after the media; "
                f"the allowed margin is {allowed_overflow:.1f} seconds"
            )
        end_position_ratio = last_cue_seconds / duration if duration is not None else None
    except Exception as error:
        journal.fail(failure_from_exception(error))
        raise

    fit_values = [
        StageEvidenceValue(
            name="cue-count",
            value=len(document.cues),
            unit="cues",
        ),
        StageEvidenceValue(
            name="first-cue",
            value=first_cue_seconds,
            unit="seconds",
        ),
        StageEvidenceValue(
            name="last-cue",
            value=last_cue_seconds,
            unit="seconds",
        ),
        StageEvidenceValue(
            name="span",
            value=span_seconds,
            unit="seconds",
        ),
        StageEvidenceValue(
            name="overflow",
            value=overflow,
            unit="seconds",
        ),
        StageEvidenceValue(
            name="allowed-overflow",
            value=allowed_overflow,
            unit="seconds",
        ),
    ]
    if duration is not None and end_position_ratio is not None:
        fit_values.extend(
            [
                StageEvidenceValue(
                    name="media-duration",
                    value=duration,
                    unit="seconds",
                ),
                StageEvidenceValue(
                    name="end-position-ratio",
                    value=end_position_ratio,
                ),
            ]
        )
    journal.complete(
        evidence=[
            StageEvidence(
                code="media-fit",
                source="subtitle fit assessor",
                summary="Subtitle timing fits within the media timeline margin",
                resource_id="source-subtitle",
                values=fit_values,
            )
        ]
    )

    return SubtitleMediaFit(
        cue_count=len(document.cues),
        first_cue_seconds=first_cue_seconds,
        last_cue_seconds=last_cue_seconds,
        span_seconds=span_seconds,
        media_duration_seconds=duration,
        end_position_ratio=end_position_ratio,
        overflow_seconds=overflow,
        allowed_overflow_seconds=allowed_overflow,
        lint_warning_count=lint.warning_count,
        stages=journal.records,
    )


def _allowed_timeline_overflow(media_duration_seconds: float | None) -> float:
    if media_duration_seconds is None:
        return 0.0
    return max(10.0, min(60.0, media_duration_seconds * 0.01))
