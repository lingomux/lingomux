import urllib.request

import pytest
from pydantic import SecretStr

from lingomux.acquisition.http import HttpPayload
from lingomux.acquisition.models import MediaHash, MediaIdentity
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.opensubtitles import (
    OpenSubtitlesProvider,
    opensubtitles_from_environment,
    parse_opensubtitles_search,
)
from lingomux.acquisition.provider import (
    AcquisitionRequestLimits,
    SubtitleCandidate,
    SubtitleSearchRequest,
)
from lingomux.errors import ExternalToolError


def test_parse_opensubtitles_search_builds_file_candidates() -> None:
    report = parse_opensubtitles_search(
        {
            "total_count": 2,
            "total_pages": 1,
            "data": [
                {
                    "id": "100",
                    "attributes": {
                        "language": "fa",
                        "release": "Example.2026.1080p",
                        "format": "srt",
                        "fps": 23.976,
                        "hearing_impaired": True,
                        "files": [
                            {"file_id": 501, "file_name": "Example.fa.srt"},
                            {"file_id": 502, "file_name": "Example.forced.fa.srt"},
                        ],
                    },
                }
            ],
        },
        maximum_candidates=10,
    )

    assert [item.candidate_id for item in report.candidates] == ["file:501", "file:502"]
    assert report.candidates[0].language == "fa"
    assert report.candidates[0].subtype == "sdh"
    assert report.candidates[0].frame_rate is not None
    assert report.candidates[0].frame_rate.frames_per_second == 23.976


def test_parse_opensubtitles_search_rejects_unsafe_file_names() -> None:
    report = parse_opensubtitles_search(
        {
            "data": [
                {
                    "id": 100,
                    "attributes": {
                        "language": "en",
                        "files": [{"file_id": 501, "file_name": "../escape.srt"}],
                    },
                }
            ]
        },
        maximum_candidates=10,
    )

    assert report.candidates == ()
    assert report.rejected_file_count == 1


def test_parse_opensubtitles_search_honors_candidate_limit() -> None:
    report = parse_opensubtitles_search(
        {
            "data": [
                {
                    "id": 100,
                    "attributes": {
                        "language": "en",
                        "files": [
                            {"file_id": 501, "file_name": "one.srt"},
                            {"file_id": 502, "file_name": "two.srt"},
                        ],
                    },
                }
            ]
        },
        maximum_candidates=1,
    )

    assert [item.candidate_id for item in report.candidates] == ["file:501"]


def test_opensubtitles_provider_searches_with_consent() -> None:
    seen_url = ""

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        nonlocal seen_url
        seen_url = request.full_url
        assert request.headers["Api-key"] == "example-api-key"
        assert request.headers["User-agent"] == "LingoMux v0.1"
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=(
                b'{"data":[{"id":"100","attributes":{"language":"fa","files":['
                b'{"file_id":501,"file_name":"Example.fa.srt"}]}}]}'
            ),
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    result = provider.search(
        SubtitleSearchRequest(
            media=MediaIdentity(title="Example Film", year=2026),
            language="fa",
        )
    )

    assert "languages=fa" in seen_url
    assert "query=Example+Film" in seen_url
    assert "year=2026" in seen_url
    assert result.candidates[0].candidate_id == "file:501"
    assert result.provider.provider_id == "opensubtitles"


def test_opensubtitles_provider_prefers_file_hash_search() -> None:
    seen_urls: list[str] = []

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        seen_urls.append(request.full_url)
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=(
                b'{"data":[{"id":"100","attributes":{"language":"fa",'
                b'"moviehash_match":true,"files":['
                b'{"file_id":501,"file_name":"Example.fa.srt"}]}}]}'
            ),
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    result = provider.search(
        SubtitleSearchRequest(
            media=MediaIdentity(
                title="Renamed File",
                file_size_bytes=131_072,
                hashes=[MediaHash(algorithm="opensubtitles", digest="0123456789abcdef")],
            ),
            language="fa",
        )
    )

    assert len(seen_urls) == 1
    assert "moviehash=0123456789abcdef" in seen_urls[0]
    assert "moviebytesize=131072" in seen_urls[0]
    assert "query=" not in seen_urls[0]
    assert result.candidates[0].media_hash_match is True


def test_opensubtitles_provider_falls_back_to_name_after_empty_hash() -> None:
    seen_urls: list[str] = []

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        seen_urls.append(request.full_url)
        content = (
            b'{"data":[]}'
            if len(seen_urls) == 1
            else (
                b'{"data":[{"id":"100","attributes":{"language":"fa","files":['
                b'{"file_id":501,"file_name":"Example.Film.2026.fa.srt"}]}}]}'
            )
        )
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=content,
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    result = provider.search(
        SubtitleSearchRequest(
            media=MediaIdentity(
                title="Example Film",
                year=2026,
                file_size_bytes=131_072,
                hashes=[MediaHash(algorithm="opensubtitles", digest="0123456789abcdef")],
            ),
            language="fa",
        )
    )

    assert len(seen_urls) == 2
    assert "moviehash=" in seen_urls[0]
    assert "query=Example+Film" in seen_urls[1]
    assert "year=2026" in seen_urls[1]
    assert result.candidates[0].candidate_id == "file:501"


@pytest.mark.parametrize(
    "response_media_type",
    ["application/x-subrip; charset=utf-8", "application/x-subrip invalid"],
)
def test_opensubtitles_provider_downloads_candidate(response_media_type: str) -> None:
    requests: list[urllib.request.Request] = []

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        requests.append(request)
        if request.full_url.endswith("/download"):
            assert request.method == "POST"
            assert request.data == b'{"file_id":501}'
            return HttpPayload(
                status=200,
                final_url=request.full_url,
                headers={"content-type": "application/json"},
                content=(
                    b'{"link":"https://dl.opensubtitles.com/download/501",'
                    b'"file_name":"Example.fa.srt"}'
                ),
            )
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={"content-type": response_media_type},
            content=b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    result = provider.download(
        SubtitleCandidate(
            provider_id="opensubtitles",
            candidate_id="file:501",
            language="fa",
            file_name="Example.fa.srt",
        ),
        limits=AcquisitionRequestLimits(),
    )

    assert [request.method for request in requests] == ["POST", "GET"]
    assert result.file_name == "Example.fa.srt"
    assert result.media_type == "application/x-subrip"
    assert result.content.endswith(b"Salam\n")


def test_opensubtitles_factory_reads_api_key_environment() -> None:
    provider = opensubtitles_from_environment(
        policy=ProviderNetworkPolicy(),
        environment={"OPENSUBTITLES_API_KEY": "example-api-key"},
    )

    assert provider.identity.provider_id == "opensubtitles"
    assert provider.identity.capabilities.cache_policy.search_ttl_seconds == 300
    assert provider.identity.capabilities.cache_policy.download_ttl_seconds == 0
    assert provider.identity.capabilities.retry_policy.max_attempts == 3
    assert provider.identity.capabilities.quota_policy.accounting == "provider-managed"


def test_opensubtitles_factory_reports_missing_api_key() -> None:
    with pytest.raises(ExternalToolError, match="OPENSUBTITLES_API_KEY"):
        opensubtitles_from_environment(
            policy=ProviderNetworkPolicy(),
            environment={},
        )


def test_opensubtitles_download_honors_request_limit() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        content = (
            b'{"link":"https://dl.opensubtitles.com/download/501","file_name":"Example.fa.srt"}'
            if request.full_url.endswith("/download")
            else b"too large"
        )
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=content,
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    candidate = SubtitleCandidate(
        provider_id="opensubtitles",
        candidate_id="file:501",
        language="fa",
        file_name="Example.fa.srt",
    )

    with pytest.raises(ExternalToolError, match="exceeds 4 bytes"):
        provider.download(candidate, limits=AcquisitionRequestLimits(max_download_bytes=4))


def test_opensubtitles_download_rejects_unsafe_response_file_name() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        content = (
            b'{"link":"https://dl.opensubtitles.com/download/501","file_name":"../escape.srt"}'
            if request.full_url.endswith("/download")
            else b"subtitle data"
        )
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=content,
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )
    candidate = SubtitleCandidate(
        provider_id="opensubtitles",
        candidate_id="file:501",
        language="fa",
        file_name="Example.fa.srt",
    )

    with pytest.raises(ExternalToolError, match="returned invalid download data"):
        provider.download(candidate, limits=AcquisitionRequestLimits())
