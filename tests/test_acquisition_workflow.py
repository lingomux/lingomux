from pathlib import Path

from pytest import MonkeyPatch

from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.workflow import acquire_media_subtitle
from lingomux.alignment import ActivityAlignment, AudioSyncReport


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


def test_acquire_media_subtitle_downloads_ranked_match(tmp_path: Path) -> None:
    media = tmp_path / "Example.Film.2026.mkv"
    media.write_bytes(b"fixture")

    report = acquire_media_subtitle(FixtureProvider(), media, language="fa")

    output = tmp_path / "Example.Film.2026.fa.srt"
    assert report.output == str(output.resolve())
    assert output.read_bytes().endswith(b"Salam\n")
    assert report.candidate_id == "file:501"
    assert report.media_hash_match is True
    assert report.synchronized is False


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
    assert report.sync_report.alignment.offset_us == 500_000
