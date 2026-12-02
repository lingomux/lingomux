import lingomux.acquisition as acquisition
from lingomux.acquisition.archive import (
    ArchiveEntry,
    ArchiveExtractionResult,
    ArchiveInspection,
    ArchivePolicy,
    ExtractedArchiveEntry,
    extract_inspected_subtitle_archive,
    inspect_subtitle_archive,
)
from lingomux.acquisition.opensubtitles import (
    OPENSUBTITLES_API_KEY_ENV,
    OpenSubtitlesProvider,
    opensubtitles_from_environment,
    opensubtitles_identity,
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


def test_acquisition_exports_archive_quarantine_api() -> None:
    assert acquisition.ArchiveEntry is ArchiveEntry
    assert acquisition.ArchiveExtractionResult is ArchiveExtractionResult
    assert acquisition.ArchiveInspection is ArchiveInspection
    assert acquisition.ArchivePolicy is ArchivePolicy
    assert acquisition.ExtractedArchiveEntry is ExtractedArchiveEntry
    assert acquisition.extract_inspected_subtitle_archive is extract_inspected_subtitle_archive
    assert acquisition.inspect_subtitle_archive is inspect_subtitle_archive
    assert {
        "ArchiveEntry",
        "ArchiveExtractionResult",
        "ArchiveInspection",
        "ArchivePolicy",
        "ExtractedArchiveEntry",
        "extract_inspected_subtitle_archive",
        "inspect_subtitle_archive",
    } <= set(acquisition.__all__)


def test_acquisition_exports_candidate_ranking_api() -> None:
    assert acquisition.CandidateScoreReason is CandidateScoreReason
    assert acquisition.RankedSubtitleCandidate is RankedSubtitleCandidate
    assert acquisition.SubtitleCandidateRanking is SubtitleCandidateRanking
    assert acquisition.rank_subtitle_candidates is rank_subtitle_candidates
    assert acquisition.unique_best_candidate is unique_best_candidate
    assert {
        "CandidateScoreReason",
        "RankedSubtitleCandidate",
        "SubtitleCandidateRanking",
        "rank_subtitle_candidates",
        "unique_best_candidate",
    } <= set(acquisition.__all__)


def test_acquisition_exports_opensubtitles_api() -> None:
    assert acquisition.OPENSUBTITLES_API_KEY_ENV is OPENSUBTITLES_API_KEY_ENV
    assert acquisition.OpenSubtitlesProvider is OpenSubtitlesProvider
    assert acquisition.opensubtitles_from_environment is opensubtitles_from_environment
    assert acquisition.opensubtitles_identity is opensubtitles_identity
    assert {
        "OPENSUBTITLES_API_KEY_ENV",
        "OpenSubtitlesProvider",
        "ProviderNetworkPolicy",
        "opensubtitles_from_environment",
        "opensubtitles_identity",
    } <= set(acquisition.__all__)


def test_acquisition_exports_provider_registry_api() -> None:
    assert acquisition.AcquisitionCacheDescriptor is AcquisitionCacheDescriptor
    assert acquisition.AcquisitionProviderRegistry is AcquisitionProviderRegistry
    assert {
        "AcquisitionCacheDescriptor",
        "AcquisitionCachePolicy",
        "AcquisitionProviderRegistry",
        "AcquisitionQuotaPolicy",
        "AcquisitionRetryPolicy",
    } <= set(acquisition.__all__)


def test_acquisition_exports_batch_planning_api() -> None:
    assert acquisition.BatchAcquisitionItem.__name__ == "BatchAcquisitionItem"
    assert acquisition.BatchAcquisitionPlan.__name__ == "BatchAcquisitionPlan"
    assert callable(acquisition.plan_directory_acquisition)
    assert ".mkv" in acquisition.SUPPORTED_BATCH_MEDIA_SUFFIXES
    assert {
        "BatchAcquisitionItem",
        "BatchAcquisitionPlan",
        "SUPPORTED_BATCH_MEDIA_SUFFIXES",
        "plan_directory_acquisition",
    } <= set(acquisition.__all__)


def test_acquisition_exports_batch_runner_api() -> None:
    assert acquisition.BatchAcquisitionOutcome.__name__ == "BatchAcquisitionOutcome"
    assert acquisition.BatchAcquisitionRun.__name__ == "BatchAcquisitionRun"
    assert callable(acquisition.acquire_directory_subtitles)
    assert {
        "BatchAcquisitionOutcome",
        "BatchAcquisitionRun",
        "acquire_directory_subtitles",
    } <= set(acquisition.__all__)
