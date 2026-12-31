import json
from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.acquisition.batch_runner import (
    BatchAcquisitionOutcome,
    BatchAcquisitionRun,
)
from lingomux.acquisition.models import MediaIdentity
from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.ranking import rank_subtitle_candidates
from lingomux.acquisition.search import SubtitleProviderSearchReport
from lingomux.acquisition.workflow import SubtitleAcquisitionReport
from lingomux.cli import app

runner = CliRunner()


def test_subtitle_providers_reports_job_policies_without_credentials() -> None:
    invoked = runner.invoke(app, ["subtitle-providers", "--json"])

    assert invoked.exit_code == 0
    providers = json.loads(invoked.stdout)
    assert len(providers) == 1
    provider = providers[0]
    assert provider["provider_id"] == "opensubtitles"
    assert provider["capabilities"]["cache_policy"] == {
        "key_version": "v1",
        "search_ttl_seconds": 300,
        "download_ttl_seconds": 0,
    }
    assert provider["capabilities"]["retry_policy"]["max_attempts"] == 3
    assert provider["capabilities"]["quota_policy"]["accounting"] == "provider-managed"
    assert provider["terms_url"].startswith("https://")
    assert provider["attribution"]["text"]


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


def test_fetch_subtitle_writes_selected_download(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "Example.fa.srt"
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
    candidate = SubtitleCandidate(
        provider_id="fixture",
        candidate_id="file:501",
        language="fa",
        file_name="Example.fa.srt",
    )
    result = SubtitleSearchResult(provider=identity, candidates=[candidate])
    report = SubtitleProviderSearchReport(
        request=request,
        result=result,
        ranking=rank_subtitle_candidates(request, [result]),
    )

    class Provider:
        def download(self, selected: SubtitleCandidate, **kwargs: object) -> SubtitleDownloadResult:
            assert selected == candidate
            return SubtitleDownloadResult(
                provider_id="fixture",
                candidate_id=selected.candidate_id,
                file_name="Example.fa.srt",
                media_type="application/x-subrip",
                content=b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
                attribution=identity.attribution,
                terms_url=identity.terms_url,
            )

    provider = Provider()

    def fake_provider(**kwargs: object) -> Provider:
        return provider

    def fake_search(*args: object, **kwargs: object) -> SubtitleProviderSearchReport:
        return report

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)
    monkeypatch.setattr("lingomux.cli.search_media_subtitles", fake_search)

    invoked = runner.invoke(
        app,
        [
            "fetch-subtitle",
            str(media),
            "--output",
            str(output),
            "--language",
            "fa",
            "--allow-network",
        ],
    )

    assert invoked.exit_code == 0
    assert output.read_bytes().endswith(b"Salam\n")
    assert "file:501" in invoked.stdout


def test_search_title_prints_ranked_candidates(monkeypatch: MonkeyPatch) -> None:
    request = SubtitleSearchRequest(
        media=MediaIdentity(title="Example Show", year=2026, season=2, episode=3),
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
                candidate_id="file:502",
                language="fa",
                file_name="Example.Show.S02E03.fa.srt",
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
    monkeypatch.setattr("lingomux.cli.search_named_subtitles", fake_search)

    invoked = runner.invoke(
        app,
        [
            "search-title",
            "Example Show",
            "--language",
            "fa",
            "--season",
            "2",
            "--episode",
            "3",
            "--allow-network",
        ],
    )

    assert invoked.exit_code == 0
    assert "Example Show" in invoked.stdout
    assert "Example.Show.S02E03.fa.srt" in invoked.stdout


def test_fetch_title_writes_selected_download(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    output = tmp_path / "Example.Show.S02E03.fa.srt"
    request = SubtitleSearchRequest(
        media=MediaIdentity(title="Example Show", season=2, episode=3),
        language="fa",
    )
    identity = AcquisitionProviderIdentity(
        provider_id="fixture",
        display_name="Fixture Subtitles",
        terms_url="https://example.com/terms",
        attribution=ProviderAttribution(text="Fixture data"),
        capabilities=AcquisitionProviderCapabilities(provider_id="fixture"),
    )
    candidate = SubtitleCandidate(
        provider_id="fixture",
        candidate_id="file:502",
        language="fa",
        file_name=output.name,
    )
    result = SubtitleSearchResult(provider=identity, candidates=[candidate])
    report = SubtitleProviderSearchReport(
        request=request,
        result=result,
        ranking=rank_subtitle_candidates(request, [result]),
    )

    class Provider:
        def download(self, selected: SubtitleCandidate, **kwargs: object) -> SubtitleDownloadResult:
            assert selected == candidate
            return SubtitleDownloadResult(
                provider_id="fixture",
                candidate_id=selected.candidate_id,
                file_name=output.name,
                media_type="application/x-subrip",
                content=b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
                attribution=identity.attribution,
                terms_url=identity.terms_url,
            )

    provider = Provider()

    def fake_provider(**kwargs: object) -> Provider:
        return provider

    def fake_search(*args: object, **kwargs: object) -> SubtitleProviderSearchReport:
        return report

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)
    monkeypatch.setattr("lingomux.cli.search_named_subtitles", fake_search)

    invoked = runner.invoke(
        app,
        [
            "fetch-title",
            "Example Show",
            "--output",
            str(output),
            "--language",
            "fa",
            "--season",
            "2",
            "--episode",
            "3",
            "--allow-network",
        ],
    )

    assert invoked.exit_code == 0
    assert output.read_bytes().endswith(b"Salam\n")
    assert "file:502" in invoked.stdout


def test_acquire_uses_default_output_and_short_options(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "Example.Film.2026.fa.srt"
    report = SubtitleAcquisitionReport(
        output=str(output),
        provider_id="fixture",
        provider_name="Fixture Subtitles",
        candidate_id="file:501",
        source_file_name="Example.fa.srt",
        downloaded_bytes=45,
        candidate_count=1,
        media_hash_match=True,
        synchronized=False,
    )

    def fake_provider(**kwargs: object) -> object:
        return object()

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)

    def fake_acquire(*args: object, **kwargs: object) -> SubtitleAcquisitionReport:
        assert kwargs["language"] == "fa"
        assert kwargs["output"] is None
        assert kwargs["sync_audio"] is False
        assert kwargs["archive_member"] is None
        assert kwargs["source_encoding"] == "windows-1256"
        return report

    monkeypatch.setattr("lingomux.cli.acquire_media_subtitle", fake_acquire)

    invoked = runner.invoke(
        app,
        ["acquire", str(media), "-l", "fa", "--allow-network", "--source-encoding", "windows-1256"],
    )

    assert invoked.exit_code == 0
    assert str(output) in invoked.stdout
    assert "hash match  yes" in invoked.stdout


def test_acquire_batch_runs_a_directory_with_one_command(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Show.S01E01.mkv"
    media.write_bytes(b"fixture")
    state = tmp_path / ".lingomux-acquire-fa.json"
    output = tmp_path / "Show.S01E01.fa.srt"
    report = BatchAcquisitionRun(
        provider_id="fixture",
        directory=str(tmp_path),
        state_path=str(state),
        language="fa",
        recursive=True,
        items=[
            BatchAcquisitionOutcome(
                media_path=str(media),
                status="downloaded",
                output_paths=[str(output)],
                candidate_id="file:501",
                attempt_count=1,
            )
        ],
    )

    def fake_provider(**kwargs: object) -> object:
        return object()

    def fake_batch(*args: object, **kwargs: object) -> BatchAcquisitionRun:
        assert args[1] == tmp_path
        assert kwargs["language"] == "fa"
        assert kwargs["recursive"] is True
        assert kwargs["sync_audio"] is False
        return report

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)
    monkeypatch.setattr("lingomux.cli.acquire_directory_subtitles", fake_batch)

    invoked = runner.invoke(
        app,
        ["acquire-batch", str(tmp_path), "-l", "fa", "--allow-network"],
    )

    assert invoked.exit_code == 0
    assert f"state       {state}" in invoked.stdout
    assert "downloaded  1" in invoked.stdout
    assert "failed      0" in invoked.stdout
