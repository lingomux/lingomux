from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.acquisition.identity import media_identity_from_name, media_identity_from_path
from lingomux.acquisition.models import MediaIdentity
from lingomux.acquisition.provider import (
    AcquisitionRequestLimits,
    SubtitleAcquisitionProvider,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.ranking import SubtitleCandidateRanking, rank_subtitle_candidates
from lingomux.subtitles import SubtitleSubtype


class SubtitleProviderSearchReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    request: SubtitleSearchRequest
    result: SubtitleSearchResult
    ranking: SubtitleCandidateRanking


def search_media_subtitles(
    provider: SubtitleAcquisitionProvider,
    media: Path,
    *,
    language: str,
    title: str | None = None,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
    limits: AcquisitionRequestLimits | None = None,
) -> SubtitleProviderSearchReport:
    return _search_subtitles(
        provider,
        media_identity_from_path(
            media,
            title=title,
            year=year,
            season=season,
            episode=episode,
            include_fingerprint=True,
        ),
        language=language,
        subtype=subtype,
        limits=limits,
    )


def search_named_subtitles(
    provider: SubtitleAcquisitionProvider,
    title: str,
    *,
    language: str,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
    limits: AcquisitionRequestLimits | None = None,
) -> SubtitleProviderSearchReport:
    return _search_subtitles(
        provider,
        media_identity_from_name(
            title,
            year=year,
            season=season,
            episode=episode,
        ),
        language=language,
        subtype=subtype,
        limits=limits,
    )


def _search_subtitles(
    provider: SubtitleAcquisitionProvider,
    media: MediaIdentity,
    *,
    language: str,
    subtype: SubtitleSubtype,
    limits: AcquisitionRequestLimits | None,
) -> SubtitleProviderSearchReport:
    request = SubtitleSearchRequest(
        media=media,
        language=language,
        subtype=subtype,
        limits=limits or AcquisitionRequestLimits(),
    )
    result = provider.search(request)
    ranking = rank_subtitle_candidates(request, [result])
    return SubtitleProviderSearchReport(request=request, result=result, ranking=ranking)
