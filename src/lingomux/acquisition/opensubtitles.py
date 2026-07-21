from __future__ import annotations

from fractions import Fraction

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lingomux.acquisition.models import FrameRate
from lingomux.acquisition.provider import SubtitleCandidate
from lingomux.errors import ExternalToolError
from lingomux.subtitles import SubtitleSubtype


class OpenSubtitlesFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    file_id: int = Field(gt=0)
    file_name: str = Field(min_length=1, max_length=255)


class OpenSubtitlesAttributes(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language: str = Field(min_length=2, max_length=100)
    release: str | None = Field(default=None, max_length=500)
    format: str | None = Field(default=None, max_length=32)
    fps: float | None = Field(default=None, gt=0, le=1_000, allow_inf_nan=False)
    hearing_impaired: bool = False
    foreign_parts_only: bool = False
    files: tuple[OpenSubtitlesFile, ...]


class OpenSubtitlesItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | int
    attributes: OpenSubtitlesAttributes


class OpenSubtitlesSearchPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: tuple[OpenSubtitlesItem, ...]
    total_count: int | None = Field(default=None, ge=0)
    total_pages: int | None = Field(default=None, ge=0)


class OpenSubtitlesParseReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    candidates: tuple[SubtitleCandidate, ...]
    rejected_file_count: int = Field(ge=0)
    total_count: int | None
    total_pages: int | None


def parse_opensubtitles_search(
    payload: object,
    *,
    maximum_candidates: int,
) -> OpenSubtitlesParseReport:
    try:
        parsed = OpenSubtitlesSearchPayload.model_validate(payload)
    except ValidationError as error:
        raise ExternalToolError("OpenSubtitles returned invalid search data") from error
    candidates: list[SubtitleCandidate] = []
    rejected = 0
    for item in parsed.data:
        for file in item.attributes.files:
            if len(candidates) >= maximum_candidates:
                break
            try:
                candidates.append(
                    SubtitleCandidate(
                        provider_id="opensubtitles",
                        candidate_id=f"file:{file.file_id}",
                        language=item.attributes.language,
                        subtype=_subtype(item.attributes),
                        release_name=item.attributes.release,
                        file_name=file.file_name,
                        format=item.attributes.format,
                        frame_rate=_frame_rate(item.attributes.fps),
                    )
                )
            except ValidationError:
                rejected += 1
        if len(candidates) >= maximum_candidates:
            break
    return OpenSubtitlesParseReport(
        candidates=tuple(candidates),
        rejected_file_count=rejected,
        total_count=parsed.total_count,
        total_pages=parsed.total_pages,
    )


def _subtype(attributes: OpenSubtitlesAttributes) -> SubtitleSubtype:
    if attributes.foreign_parts_only:
        return SubtitleSubtype.FORCED
    if attributes.hearing_impaired:
        return SubtitleSubtype.SDH
    return SubtitleSubtype.FULL_DIALOGUE


def _frame_rate(value: float | None) -> FrameRate | None:
    if value is None:
        return None
    fraction = Fraction(str(value)).limit_denominator(100_000)
    return FrameRate(numerator=fraction.numerator, denominator=fraction.denominator)
