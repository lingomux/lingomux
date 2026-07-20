from pathlib import Path

import pytest
from pydantic import ValidationError

from lingomux.acquisition import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionRequestLimits,
    MediaIdentity,
    ProviderAttribution,
    SubtitleAcquisitionProvider,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.subtitles import SubtitleSubtype


def provider_identity(provider_id: str = "fixture-api") -> AcquisitionProviderIdentity:
    return AcquisitionProviderIdentity(
        provider_id=provider_id,
        display_name=" Fixture Provider ",
        terms_url="https://example.com/terms",
        attribution=ProviderAttribution(
            text=" Subtitles supplied by Fixture Provider ",
            url="https://example.com/attribution",
        ),
        capabilities=AcquisitionProviderCapabilities(
            provider_id=provider_id,
            supported_languages=["ENG", "fa_IR"],
            supported_subtypes=[SubtitleSubtype.FULL_DIALOGUE, SubtitleSubtype.SDH],
        ),
    )


def candidate(provider_id: str = "fixture-api") -> SubtitleCandidate:
    return SubtitleCandidate(
        provider_id=provider_id,
        candidate_id="release:123.v2",
        language="FAS",
        subtype=SubtitleSubtype.FORCED,
        release_name=" Example.Release.Group ",
        file_name=" example.fa.srt ",
        format=" SRT ",
        duration_us=7_200_000_000,
        download_size_bytes=32_000,
    )


def test_search_contracts_normalize_and_freeze_values() -> None:
    identity = provider_identity("Fixture_API")
    request = SubtitleSearchRequest.model_validate(
        {
            "media": MediaIdentity(title="Example Film"),
            "language": "ENG",
            "subtype": " SDH ",
            "limits": AcquisitionRequestLimits(
                max_candidates=25,
                max_download_bytes=1_000_000,
            ),
        }
    )
    item = candidate("FIXTURE_API")
    result = SubtitleSearchResult(provider=identity, candidates=[item])

    assert identity.provider_id == "fixture-api"
    assert identity.display_name == "Fixture Provider"
    assert identity.capabilities.supported_languages == ("en", "fa-IR")
    assert identity.capabilities.supported_subtypes == (
        SubtitleSubtype.FULL_DIALOGUE,
        SubtitleSubtype.SDH,
    )
    assert request.language == "en"
    assert request.subtype is SubtitleSubtype.SDH
    assert item.language == "fa"
    assert item.subtype is SubtitleSubtype.FORCED
    assert item.release_name == "Example.Release.Group"
    assert isinstance(result.candidates, tuple)


@pytest.mark.parametrize(
    "terms_url",
    [
        "ftp://example.com/terms",
        "terms.html",
        "file:///terms",
        "https://example.com/terms here",
    ],
)
def test_provider_identity_requires_http_terms_url(terms_url: str) -> None:
    with pytest.raises(ValidationError):
        AcquisitionProviderIdentity(
            provider_id="fixture-api",
            display_name="Fixture",
            terms_url=terms_url,
            attribution=ProviderAttribution(text="Fixture attribution"),
            capabilities=AcquisitionProviderCapabilities(provider_id="fixture-api"),
        )


def test_provider_identity_requires_matching_capability_id() -> None:
    with pytest.raises(ValidationError, match="capability identity"):
        AcquisitionProviderIdentity(
            provider_id="fixture-api",
            display_name="Fixture",
            terms_url="https://example.com/terms",
            attribution=ProviderAttribution(text="Fixture attribution"),
            capabilities=AcquisitionProviderCapabilities(provider_id="other-api"),
        )


def test_provider_capabilities_require_an_operation() -> None:
    with pytest.raises(ValidationError, match="support search or download"):
        AcquisitionProviderCapabilities(
            provider_id="fixture-api",
            search=False,
            download=False,
        )


@pytest.mark.parametrize("candidate_id", ["", " release:1", "release/1", "release 1", "x" * 257])
def test_candidate_ids_use_a_stable_format(candidate_id: str) -> None:
    with pytest.raises(ValidationError):
        SubtitleCandidate(
            provider_id="fixture-api",
            candidate_id=candidate_id,
            language="en",
        )


@pytest.mark.parametrize(
    "values",
    [
        {"max_candidates": 0},
        {"max_download_bytes": 0},
        {"max_candidates": 1_001},
    ],
)
def test_request_limits_reject_invalid_values(values: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        AcquisitionRequestLimits.model_validate(values)


def test_candidate_and_download_sizes_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        SubtitleCandidate(
            provider_id="fixture-api",
            candidate_id="release:1",
            language="en",
            download_size_bytes=0,
        )

    with pytest.raises(ValidationError):
        SubtitleDownloadResult(
            provider_id="fixture-api",
            candidate_id="release:1",
            file_name="example.srt",
            media_type="application/x-subrip",
            content=b"",
            attribution=ProviderAttribution(text="Fixture attribution"),
            terms_url="https://example.com/terms",
        )


def test_search_result_rejects_provider_and_candidate_id_conflicts() -> None:
    with pytest.raises(ValidationError, match="provider IDs"):
        SubtitleSearchResult(provider=provider_identity(), candidates=[candidate("other-api")])

    item = candidate()
    with pytest.raises(ValidationError, match="unique"):
        SubtitleSearchResult(provider=provider_identity(), candidates=[item, item])


def test_download_result_is_immutable_and_records_provider_terms() -> None:
    result = SubtitleDownloadResult(
        provider_id="Fixture_API",
        candidate_id="release:123.v2",
        file_name="example.fa.srt",
        media_type="Application/X-SubRip",
        content=b"subtitle bytes",
        attribution=ProviderAttribution(text="Fixture attribution"),
        terms_url="https://example.com/terms",
    )

    assert result.provider_id == "fixture-api"
    assert result.media_type == "application/x-subrip"
    assert result.size_bytes == 14
    assert result.terms_url == "https://example.com/terms"
    with pytest.raises(ValidationError):
        result.__setattr__("file_name", "changed.srt")


@pytest.mark.parametrize(
    "file_name",
    [
        "../escape.srt",
        "folder/subtitle.srt",
        "folder\\subtitle.srt",
        "C:subtitle.srt",
        "CON.srt",
        "subtitle.srt.",
        "subtitle\nname.srt",
    ],
)
def test_acquisition_records_reject_unsafe_file_names(file_name: str) -> None:
    with pytest.raises(ValidationError, match="safe plain file name"):
        SubtitleCandidate(
            provider_id="fixture-api",
            candidate_id="release:1",
            language="en",
            file_name=file_name,
        )
    with pytest.raises(ValidationError, match="safe plain file name"):
        SubtitleDownloadResult(
            provider_id="fixture-api",
            candidate_id="release:1",
            file_name=file_name,
            media_type="application/x-subrip",
            content=b"subtitle bytes",
            attribution=ProviderAttribution(text="Fixture attribution"),
            terms_url="https://example.com/terms",
        )


@pytest.mark.parametrize("media_type", ["", "text", "text /plain", "text/plain; charset=utf-8"])
def test_download_result_requires_a_bare_media_type(media_type: str) -> None:
    with pytest.raises(ValidationError):
        SubtitleDownloadResult(
            provider_id="fixture-api",
            candidate_id="release:1",
            file_name="subtitle.srt",
            media_type=media_type,
            content=b"subtitle bytes",
            attribution=ProviderAttribution(text="Fixture attribution"),
            terms_url="https://example.com/terms",
        )


class FixtureProvider:
    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return provider_identity()

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        del request
        return SubtitleSearchResult(provider=self.identity, candidates=[candidate()])

    def download(
        self,
        candidate: SubtitleCandidate,
        *,
        limits: AcquisitionRequestLimits,
    ) -> SubtitleDownloadResult:
        del limits
        return SubtitleDownloadResult(
            provider_id=candidate.provider_id,
            candidate_id=candidate.candidate_id,
            file_name=candidate.file_name or "subtitle.srt",
            media_type="application/x-subrip",
            content=b"subtitle bytes",
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


def test_provider_protocol_is_runtime_checkable() -> None:
    provider: SubtitleAcquisitionProvider = FixtureProvider()

    assert isinstance(provider, SubtitleAcquisitionProvider)
    request = SubtitleSearchRequest(media=MediaIdentity(title="Example"), language="en")
    result = provider.search(request)
    downloaded = provider.download(
        result.candidates[0],
        limits=request.limits,
    )

    assert downloaded.candidate_id == "release:123.v2"
    assert Path(downloaded.file_name).name == downloaded.file_name
