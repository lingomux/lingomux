from pathlib import Path
from urllib.request import Request

from pydantic import SecretStr

from lingomux.acquisition.http import HttpPayload
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.opensubtitles import OpenSubtitlesProvider
from lingomux.acquisition.search import search_media_subtitles, search_named_subtitles


def test_search_media_subtitles_ranks_provider_results() -> None:
    def transport(request: Request, *, timeout: float, maximum_bytes: int) -> HttpPayload:
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=(
                b'{"data":[{"id":"100","attributes":{"language":"fa",'
                b'"release":"Example.Film.2026.1080p","files":['
                b'{"file_id":501,"file_name":"Example.fa.srt"}]}}]}'
            ),
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )

    report = search_media_subtitles(
        provider,
        Path("Example.Film.2026.mkv"),
        language="fa",
    )

    assert report.request.media.title == "Example Film"
    assert report.ranking.ranked[0].candidate.candidate_id == "file:501"
    assert report.ranking.ranked[0].score > 0


def test_search_named_subtitles_does_not_require_media_file() -> None:
    def transport(request: Request, *, timeout: float, maximum_bytes: int) -> HttpPayload:
        assert "query=Example+Show" in request.full_url
        assert "season_number=2" in request.full_url
        assert "episode_number=3" in request.full_url
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={},
            content=b'{"data":[]}',
        )

    provider = OpenSubtitlesProvider(
        api_key=SecretStr("example-api-key"),
        policy=ProviderNetworkPolicy(allow_network=True),
        transport=transport,
    )

    report = search_named_subtitles(
        provider,
        "Example Show",
        language="fa",
        year=2026,
        season=2,
        episode=3,
    )

    assert report.request.media.title == "Example Show"
    assert report.request.media.year == 2026
    assert report.result.candidates == ()
