from lingomux.acquisition.archive import (
    ArchiveEntry,
    ArchiveExtractionResult,
    ArchiveInspection,
    ArchivePolicy,
    ExtractedArchiveEntry,
    extract_inspected_subtitle_archive,
    inspect_subtitle_archive,
    select_subtitle_archive_entry,
)
from lingomux.acquisition.download import (
    PreparedSubtitleDownload,
    SubtitleDownloadPolicy,
    prepare_subtitle_download,
)
from lingomux.acquisition.fingerprint import opensubtitles_movie_hash
from lingomux.acquisition.models import (
    FrameRate,
    MediaHash,
    MediaIdentity,
    MediaIdentityEvidence,
)
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.opensubtitles import (
    OPENSUBTITLES_API_KEY_ENV,
    OpenSubtitlesProvider,
    opensubtitles_from_environment,
)
from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionRequestLimits,
    ProviderAttribution,
    ProviderId,
    SubtitleAcquisitionProvider,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.ranking import (
    CandidateScoreReason,
    RankedSubtitleCandidate,
    SubtitleCandidateRanking,
    rank_subtitle_candidates,
    unique_best_candidate,
)
from lingomux.acquisition.workflow import SubtitleAcquisitionReport, acquire_media_subtitle

__all__ = [
    "ArchiveEntry",
    "ArchiveExtractionResult",
    "ArchiveInspection",
    "ArchivePolicy",
    "ExtractedArchiveEntry",
    "FrameRate",
    "CandidateScoreReason",
    "MediaHash",
    "MediaIdentity",
    "MediaIdentityEvidence",
    "OPENSUBTITLES_API_KEY_ENV",
    "OpenSubtitlesProvider",
    "AcquisitionProviderCapabilities",
    "AcquisitionProviderIdentity",
    "AcquisitionRequestLimits",
    "ProviderId",
    "ProviderNetworkPolicy",
    "ProviderAttribution",
    "PreparedSubtitleDownload",
    "RankedSubtitleCandidate",
    "SubtitleAcquisitionProvider",
    "SubtitleAcquisitionReport",
    "SubtitleCandidate",
    "SubtitleCandidateRanking",
    "SubtitleDownloadResult",
    "SubtitleDownloadPolicy",
    "SubtitleSearchRequest",
    "SubtitleSearchResult",
    "extract_inspected_subtitle_archive",
    "acquire_media_subtitle",
    "inspect_subtitle_archive",
    "prepare_subtitle_download",
    "select_subtitle_archive_entry",
    "opensubtitles_from_environment",
    "opensubtitles_movie_hash",
    "rank_subtitle_candidates",
    "unique_best_candidate",
]
