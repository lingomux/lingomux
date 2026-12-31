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
from lingomux.acquisition.batch import (
    SUPPORTED_BATCH_MEDIA_SUFFIXES,
    BatchAcquisitionItem,
    BatchAcquisitionPlan,
    plan_directory_acquisition,
)
from lingomux.acquisition.batch_runner import (
    BatchAcquisitionOutcome,
    BatchAcquisitionRun,
    acquire_directory_subtitles,
)
from lingomux.acquisition.download import (
    PreparedSubtitleDownload,
    SubtitleDownloadEncoding,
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
    opensubtitles_identity,
)
from lingomux.acquisition.provider import (
    AcquisitionCachePolicy,
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionQuotaPolicy,
    AcquisitionRequestLimits,
    AcquisitionRetryPolicy,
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
from lingomux.acquisition.registry import (
    AcquisitionCacheDescriptor,
    AcquisitionProviderRegistry,
)
from lingomux.acquisition.workflow import SubtitleAcquisitionReport, acquire_media_subtitle

__all__ = [
    "ArchiveEntry",
    "ArchiveExtractionResult",
    "ArchiveInspection",
    "ArchivePolicy",
    "BatchAcquisitionItem",
    "BatchAcquisitionOutcome",
    "BatchAcquisitionPlan",
    "BatchAcquisitionRun",
    "ExtractedArchiveEntry",
    "FrameRate",
    "CandidateScoreReason",
    "MediaHash",
    "MediaIdentity",
    "MediaIdentityEvidence",
    "OPENSUBTITLES_API_KEY_ENV",
    "OpenSubtitlesProvider",
    "AcquisitionCacheDescriptor",
    "AcquisitionCachePolicy",
    "AcquisitionProviderCapabilities",
    "AcquisitionProviderIdentity",
    "AcquisitionProviderRegistry",
    "AcquisitionQuotaPolicy",
    "AcquisitionRequestLimits",
    "AcquisitionRetryPolicy",
    "ProviderId",
    "ProviderNetworkPolicy",
    "ProviderAttribution",
    "SUPPORTED_BATCH_MEDIA_SUFFIXES",
    "PreparedSubtitleDownload",
    "RankedSubtitleCandidate",
    "SubtitleAcquisitionProvider",
    "SubtitleAcquisitionReport",
    "SubtitleCandidate",
    "SubtitleCandidateRanking",
    "SubtitleDownloadResult",
    "SubtitleDownloadPolicy",
    "SubtitleDownloadEncoding",
    "SubtitleSearchRequest",
    "SubtitleSearchResult",
    "extract_inspected_subtitle_archive",
    "acquire_media_subtitle",
    "acquire_directory_subtitles",
    "inspect_subtitle_archive",
    "prepare_subtitle_download",
    "select_subtitle_archive_entry",
    "opensubtitles_from_environment",
    "opensubtitles_identity",
    "opensubtitles_movie_hash",
    "plan_directory_acquisition",
    "rank_subtitle_candidates",
    "unique_best_candidate",
]
