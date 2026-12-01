from __future__ import annotations

import pytest
from pydantic import ValidationError

from lingomux.acquisition import (
    AcquisitionCachePolicy,
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionProviderRegistry,
    AcquisitionQuotaPolicy,
    AcquisitionRequestLimits,
    AcquisitionRetryPolicy,
    MediaIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)


class FixtureProvider:
    def __init__(
        self,
        provider_id: str,
        *,
        search: bool = True,
        download: bool = True,
    ) -> None:
        self._identity = AcquisitionProviderIdentity(
            provider_id=provider_id,
            display_name=f"{provider_id} subtitles",
            terms_url="https://example.com/terms",
            attribution=ProviderAttribution(
                text=f"Subtitle data from {provider_id}",
                url="https://example.com/attribution",
            ),
            capabilities=AcquisitionProviderCapabilities(
                provider_id=provider_id,
                search=search,
                download=download,
                cache_policy=AcquisitionCachePolicy(
                    key_version="v2",
                    search_ttl_seconds=600,
                    download_ttl_seconds=0,
                ),
                retry_policy=AcquisitionRetryPolicy(
                    max_attempts=3,
                    initial_delay_seconds=0.25,
                    maximum_delay_seconds=2,
                ),
                quota_policy=AcquisitionQuotaPolicy(
                    accounting="static",
                    search_requests_per_minute=20,
                    downloads_per_day=100,
                ),
            ),
        )

    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return self._identity

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        return SubtitleSearchResult(provider=self.identity, candidates=[])

    def download(
        self,
        candidate: SubtitleCandidate,
        *,
        limits: AcquisitionRequestLimits,
    ) -> SubtitleDownloadResult:
        del limits
        return SubtitleDownloadResult(
            provider_id=self.identity.provider_id,
            candidate_id=candidate.candidate_id,
            file_name="subtitle.srt",
            media_type="application/x-subrip",
            content=b"subtitle",
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


def search_request(language: str = "fa") -> SubtitleSearchRequest:
    return SubtitleSearchRequest(
        media=MediaIdentity(title="Private Film", year=2026),
        language=language,
    )


def test_registry_lists_provider_job_policies() -> None:
    registry = AcquisitionProviderRegistry([FixtureProvider("fixture")])

    identities = registry.list()

    assert len(identities) == 1
    identity = identities[0]
    assert identity.terms_url == "https://example.com/terms"
    assert identity.attribution.text == "Subtitle data from fixture"
    assert identity.capabilities.cache_policy.search_ttl_seconds == 600
    assert identity.capabilities.retry_policy.max_attempts == 3
    assert identity.capabilities.quota_policy.downloads_per_day == 100


def test_registry_builds_stable_private_search_cache_keys() -> None:
    registry = AcquisitionProviderRegistry([FixtureProvider("fixture")])
    request = search_request()

    first = registry.search_cache("FIXTURE", request)
    second = registry.search_cache("fixture", request)
    changed = registry.search_cache("fixture", search_request("en"))

    assert first == second
    assert first.cacheable is True
    assert first.expires_after_seconds == 600
    assert first.key.startswith("acq:search:fixture:v2:")
    assert "Private Film" not in first.key
    assert first.key != changed.key


def test_registry_builds_download_cache_keys_and_disables_storage() -> None:
    registry = AcquisitionProviderRegistry([FixtureProvider("fixture")])
    candidate = SubtitleCandidate(
        provider_id="fixture",
        candidate_id="file:501",
        language="fa",
    )

    descriptor = registry.download_cache(
        candidate,
        limits=AcquisitionRequestLimits(max_download_bytes=1_000_000),
    )

    assert descriptor.operation == "download"
    assert descriptor.cacheable is False
    assert descriptor.expires_after_seconds == 0
    assert descriptor.key.startswith("acq:download:fixture:v2:")


def test_registry_rejects_duplicate_and_unknown_providers() -> None:
    with pytest.raises(ValueError, match="Duplicate acquisition provider ID"):
        AcquisitionProviderRegistry([FixtureProvider("fixture"), FixtureProvider("fixture")])

    registry = AcquisitionProviderRegistry()
    with pytest.raises(KeyError, match="Unknown acquisition provider"):
        registry.lookup("missing")


def test_registry_rejects_unsupported_operations() -> None:
    search_registry = AcquisitionProviderRegistry([FixtureProvider("download-only", search=False)])
    with pytest.raises(ValueError, match="does not support search"):
        search_registry.search_cache("download-only", search_request())

    download_registry = AcquisitionProviderRegistry(
        [FixtureProvider("search-only", download=False)]
    )
    with pytest.raises(ValueError, match="does not support download"):
        download_registry.download_cache(
            SubtitleCandidate(
                provider_id="search-only",
                candidate_id="file:501",
                language="fa",
            ),
            limits=AcquisitionRequestLimits(),
        )


def test_provider_policies_reject_inconsistent_limits() -> None:
    with pytest.raises(ValidationError, match="delay cap"):
        AcquisitionRetryPolicy(
            max_attempts=2,
            initial_delay_seconds=2,
            maximum_delay_seconds=1,
        )
    with pytest.raises(ValidationError, match="must declare a limit"):
        AcquisitionQuotaPolicy(accounting="static")
    with pytest.raises(ValidationError, match="only static"):
        AcquisitionQuotaPolicy(
            accounting="provider-managed",
            downloads_per_day=100,
        )
