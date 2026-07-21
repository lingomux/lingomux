from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.acquisition.models import MediaIdentity
from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.ranking import rank_subtitle_candidates
from lingomux.acquisition.search import SubtitleProviderSearchReport
from lingomux.cli import app

runner = CliRunner()


def test_search_subtitles_prints_ranked_candidates(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    request = SubtitleSearchRequest(
        media=MediaIdentity(title="Example Film", year=2026),
        language="fa",
    )
    identity = AcquisitionProviderIdentity(
        provider_id="fixture",
        display_name="Fixture Subtitles",
        terms_url="https://example.com/terms",
        attribution=ProviderAttribution(text="Fixture data"),
        capabilities=AcquisitionProviderCapabilities(provider_id="fixture"),
    )
    result = SubtitleSearchResult(
        provider=identity,
        candidates=[
            SubtitleCandidate(
                provider_id="fixture",
                candidate_id="file:501",
                language="fa",
                file_name="Example.fa.srt",
            )
        ],
    )
    report = SubtitleProviderSearchReport(
        request=request,
        result=result,
        ranking=rank_subtitle_candidates(request, [result]),
    )

    def fake_provider(**kwargs: object) -> object:
        return object()

    def fake_search(*args: object, **kwargs: object) -> SubtitleProviderSearchReport:
        return report

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)
    monkeypatch.setattr("lingomux.cli.search_media_subtitles", fake_search)

    invoked = runner.invoke(
        app,
        ["search-subtitles", str(media), "--language", "fa", "--allow-network"],
    )

    assert invoked.exit_code == 0
    assert "Fixture Subtitles" in invoked.stdout
    assert "Example.fa.srt" in invoked.stdout
