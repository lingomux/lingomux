from pathlib import Path
from urllib.request import Request

from pydantic import SecretStr

from lingomux.acquisition.http import HttpPayload
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.opensubtitles import OpenSubtitlesProvider
from lingomux.acquisition.search import search_media_subtitles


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
