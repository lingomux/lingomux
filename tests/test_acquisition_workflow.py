import zipfile
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionRequestLimits,
    AcquisitionRetryPolicy,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.workflow import acquire_media_subtitle
from lingomux.alignment import ActivityAlignment, AudioSyncReport
from lingomux.errors import InvalidInputError, RetryableProviderError
from lingomux.stages import StageFailureKind, StageKind, StageRecord, StageState


class FixtureProvider:
    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return AcquisitionProviderIdentity(
            provider_id="fixture",
            display_name="Fixture Subtitles",
            terms_url="https://example.com/terms",
            attribution=ProviderAttribution(text="Fixture data"),
            capabilities=AcquisitionProviderCapabilities(provider_id="fixture"),
        )

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        return SubtitleSearchResult(
            provider=self.identity,
            candidates=[
                SubtitleCandidate(
                    provider_id="fixture",
                    candidate_id="file:501",
                    language=request.language,
                    release_name="Example.Film.2026",
                    file_name="Example.fa.srt",
                    media_hash_match=True,
                )
            ],
        )

    def download(
        self,
        candidate: SubtitleCandidate,
        **kwargs: object,
    ) -> SubtitleDownloadResult:
        return SubtitleDownloadResult(
            provider_id="fixture",
            candidate_id=candidate.candidate_id,
            file_name="Example.fa.srt",
            media_type="application/x-subrip",
            content=b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


class ArchiveFixtureProvider(FixtureProvider):
    def __init__(self, archive: Path) -> None:
        self.archive = archive

    def download(
        self,
        candidate: SubtitleCandidate,
        **kwargs: object,
    ) -> SubtitleDownloadResult:
        return SubtitleDownloadResult(
            provider_id="fixture",
            candidate_id=candidate.candidate_id,
            file_name="Example.zip",
            media_type="application/zip",
            content=self.archive.read_bytes(),
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


class VttFixtureProvider(FixtureProvider):
    def download(
        self,
        candidate: SubtitleCandidate,
        **kwargs: object,
    ) -> SubtitleDownloadResult:
        return SubtitleDownloadResult(
            provider_id="fixture",
            candidate_id=candidate.candidate_id,
            file_name="Example.fa.vtt",
            media_type="text/vtt",
            content=b"WEBVTT\n\n00:00.000 --> 00:01.000\nSalam\n",
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


class ReplacingFixtureProvider(FixtureProvider):
    def __init__(self, media: Path) -> None:
        self.media = media

    def download(
        self,
        candidate: SubtitleCandidate,
        **kwargs: object,
    ) -> SubtitleDownloadResult:
        result = super().download(candidate, **kwargs)
        self.media.write_bytes(b"replacement media")
        return result


class RetryingFixtureProvider(FixtureProvider):
    def __init__(
        self,
        *,
        search_failures: int = 0,
        download_failure: bool = False,
    ) -> None:
        self.search_failures = search_failures
        self.download_failure = download_failure
        self.search_calls = 0
        self.download_calls = 0

    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return AcquisitionProviderIdentity(
            provider_id="fixture",
            display_name="Fixture Subtitles",
            terms_url="https://example.com/terms",
            attribution=ProviderAttribution(text="Fixture data"),
            capabilities=AcquisitionProviderCapabilities(
                provider_id="fixture",
                retry_policy=AcquisitionRetryPolicy(
                    max_attempts=3,
                    initial_delay_seconds=0.25,
                    maximum_delay_seconds=0.4,
                ),
            ),
        )

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        self.search_calls += 1
        if self.search_failures > 0:
            self.search_failures -= 1
            raise RetryableProviderError("temporary search failure")
        return super().search(request)

    def download(
        self,
        candidate: SubtitleCandidate,
        **kwargs: object,
    ) -> SubtitleDownloadResult:
        self.download_calls += 1
        if self.download_failure:
            raise RetryableProviderError("uncertain download failure")
        return super().download(candidate, **kwargs)


def test_acquire_media_subtitle_downloads_ranked_match(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    observed: list[StageRecord] = []

    report = acquire_media_subtitle(
        FixtureProvider(),
        media,
        language="fa",
        stage_callback=observed.append,
    )

    output = tmp_path / "Example.Film.2026.fa.srt"
    assert report.output == str(output.resolve())
    assert output.read_bytes().endswith(b"Salam\n")
    assert report.candidate_id == "file:501"
    assert report.media_hash_match is True
    assert report.synchronized is False
    assert [record.stage for record in report.stages] == [
        StageKind.INSPECT,
        StageKind.ACQUIRE,
        StageKind.ALIGN,
        StageKind.PUBLISH,
    ]
    assert [record.state for record in report.stages] == [
        StageState.COMPLETED,
        StageState.COMPLETED,
        StageState.SKIPPED,
        StageState.COMPLETED,
    ]
    assert observed[-1] == report.stages[-1]
    assert all(
        resource.location is None
        for record in report.stages
        for resource in (*record.inputs, *record.outputs)
    )
    acquisition_values = {value.name: value.value for value in report.stages[1].evidence[0].values}
    assert acquisition_values == {
        "provider-id": "fixture",
        "provider-name": "Fixture Subtitles",
        "candidate-id": "file:501",
        "candidate-count": 1,
        "search-attempts": 1,
        "media-hash-match": True,
        "downloaded-bytes": report.downloaded_bytes,
    }
    assert report.stages[-1].outputs[0].size_bytes == output.stat().st_size


def test_acquire_media_subtitle_retries_search_only(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    provider = RetryingFixtureProvider(search_failures=2)
    delays: list[float] = []
    monkeypatch.setattr("lingomux.acquisition.workflow.time.sleep", delays.append)

    report = acquire_media_subtitle(provider, media, language="fa")

    assert report.search_attempt_count == 3
    assert provider.search_calls == 3
    assert provider.download_calls == 1
    assert delays == [0.25, 0.4]


def test_acquire_media_subtitle_does_not_replay_download(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    provider = RetryingFixtureProvider(download_failure=True)
    delays: list[float] = []
    monkeypatch.setattr("lingomux.acquisition.workflow.time.sleep", delays.append)

    with pytest.raises(RetryableProviderError, match="uncertain download failure"):
        acquire_media_subtitle(provider, media, language="fa")

    assert provider.search_calls == 1
    assert provider.download_calls == 1
    assert delays == []
    assert not (tmp_path / "Example.Film.2026.fa.srt").exists()


def test_acquire_media_subtitle_stops_at_search_retry_limit(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    provider = RetryingFixtureProvider(search_failures=3)
    delays: list[float] = []
    monkeypatch.setattr("lingomux.acquisition.workflow.time.sleep", delays.append)

    with pytest.raises(RetryableProviderError, match="temporary search failure"):
        acquire_media_subtitle(provider, media, language="fa")

    assert provider.search_calls == 3
    assert provider.download_calls == 0
    assert delays == [0.25, 0.4]
    assert not (tmp_path / "Example.Film.2026.fa.srt").exists()


def test_acquire_media_subtitle_rechecks_provider_size(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "Example.Film.2026.fa.srt"
    observed: list[StageRecord] = []

    with pytest.raises(InvalidInputError, match="byte limit"):
        acquire_media_subtitle(
            FixtureProvider(),
            media,
            language="fa",
            limits=AcquisitionRequestLimits(max_download_bytes=10),
            stage_callback=observed.append,
        )

    assert not output.exists()
    assert observed[-1].stage is StageKind.ACQUIRE
    assert observed[-1].state is StageState.FAILED
    assert observed[-1].failure is not None
    assert observed[-1].failure.kind is StageFailureKind.INVALID_INPUT


def test_acquire_media_subtitle_rejects_source_replacement(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "Example.Film.2026.fa.srt"
    observed: list[StageRecord] = []

    with pytest.raises(InvalidInputError, match="Source media changed"):
        acquire_media_subtitle(
            ReplacingFixtureProvider(media),
            media,
            language="fa",
            stage_callback=observed.append,
        )

    assert media.read_bytes() == b"replacement media"
    assert not output.exists()
    assert observed[-1].stage is StageKind.ACQUIRE
    assert observed[-1].state is StageState.FAILED


def test_acquire_media_subtitle_can_use_an_output_directory(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output_directory = tmp_path / "download"
    output_directory.mkdir()

    report = acquire_media_subtitle(
        FixtureProvider(),
        media,
        language="fa",
        output_directory=output_directory,
    )

    output = output_directory / "Example.Film.2026.fa.srt"
    assert report.output == str(output.resolve())
    assert output.read_bytes().endswith(b"Salam\n")


def test_acquire_media_subtitle_rejects_conflicting_output_locations(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    with pytest.raises(InvalidInputError, match="either output or output_directory"):
        acquire_media_subtitle(
            FixtureProvider(),
            media,
            language="fa",
            output=tmp_path / "subtitle.srt",
            output_directory=tmp_path,
        )


def test_acquire_media_subtitle_rejects_a_missing_output_directory(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    with pytest.raises(InvalidInputError, match="output directory does not exist"):
        acquire_media_subtitle(
            FixtureProvider(),
            media,
            language="fa",
            output_directory=tmp_path / "missing",
        )


def test_acquire_media_subtitle_publishes_selected_archive_member(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    archive = tmp_path / "provider.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("Example.en.srt", "1\n00:00:00,000 --> 00:00:01,000\nHi\n")
        package.writestr("Example.fa.srt", "1\n00:00:00,000 --> 00:00:01,000\nSalam\n")

    report = acquire_media_subtitle(
        ArchiveFixtureProvider(archive),
        media,
        language="fa",
        archive_member="Example.fa.srt",
    )

    output = tmp_path / "Example.Film.2026.fa.srt"
    assert output.read_bytes().endswith(b"Salam\n")
    assert report.output == str(output.resolve())
    assert report.source_file_name == "Example.zip"
    assert report.archive_member == "Example.fa.srt"


def test_acquire_media_subtitle_can_sync_before_publish(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")
    output = tmp_path / "Example.synced.fa.srt"

    def fake_sync(source_media: Path, subtitle: Path, **options: object) -> AudioSyncReport:
        assert source_media == media
        assert subtitle.read_bytes().endswith(b"Salam\n")
        target = options["output"]
        assert isinstance(target, Path)
        assert target != output.resolve()
        assert not output.exists()
        target.write_bytes(subtitle.read_bytes())
        return AudioSyncReport(
            output=str(target),
            language="fa",
            audio_stream_index=1,
            audio_track_language="fa",
            alignment=ActivityAlignment(
                offset_us=500_000,
                score=0.8,
                second_score=0.5,
                confidence_margin=0.3,
                evaluated_offsets=601,
                window_us=100_000,
                ambiguity_radius_us=1_000_000,
            ),
            cue_count=1,
            dropped_cue_count=0,
            clipped_cue_count=0,
            warning_count=0,
            audio_active_ratio=0.4,
            subtitle_active_ratio=0.3,
            selection_reasons=("requested audio track",),
        )

    monkeypatch.setattr("lingomux.acquisition.workflow.synchronize_subtitle_to_audio", fake_sync)

    report = acquire_media_subtitle(
        FixtureProvider(),
        media,
        language="fa",
        output=output,
        sync_audio=True,
    )

    assert output.read_bytes().endswith(b"Salam\n")
    assert report.synchronized is True
    assert report.sync_report is not None
    assert report.sync_report.output == str(output.resolve())
    assert report.sync_report.alignment.offset_us == 500_000
    assert report.stages[2].stage is StageKind.ALIGN
    assert report.stages[2].state is StageState.COMPLETED
    assert report.stages[-1].stage is StageKind.PUBLISH


def test_acquire_media_subtitle_rejects_audio_sync_for_vtt(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    with pytest.raises(InvalidInputError, match="requires a downloaded SRT"):
        acquire_media_subtitle(
            VttFixtureProvider(),
            media,
            language="fa",
            sync_audio=True,
        )


def test_acquire_media_subtitle_rejects_non_srt_sync_output(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    with pytest.raises(InvalidInputError, match="output must use the .srt"):
        acquire_media_subtitle(
            FixtureProvider(),
            media,
            language="fa",
            output=tmp_path / "Example.fa.vtt",
            sync_audio=True,
        )
