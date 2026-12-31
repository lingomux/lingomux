import json
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.acquisition import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionQuotaPolicy,
    AcquisitionRetryPolicy,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadEncoding,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
    acquire_directory_subtitles,
)
from lingomux.errors import InvalidInputError, RetryableProviderError


class FixtureProvider:
    def __init__(
        self,
        *,
        retry_attempts: int = 1,
        retry_delay: float = 0,
        search_requests_per_minute: int | None = None,
        downloads_per_day: int | None = None,
        retryable_failures: int = 0,
        retryable_download_failures: int = 0,
        permanent_failure: bool = False,
        content: bytes = b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
    ) -> None:
        self.search_calls = 0
        self.download_calls = 0
        self.retryable_failures = retryable_failures
        self.retryable_download_failures = retryable_download_failures
        self.permanent_failure = permanent_failure
        self.content = content
        quota = (
            AcquisitionQuotaPolicy(
                accounting="static",
                search_requests_per_minute=search_requests_per_minute,
                downloads_per_day=downloads_per_day,
            )
            if search_requests_per_minute is not None or downloads_per_day is not None
            else AcquisitionQuotaPolicy()
        )
        self._identity = AcquisitionProviderIdentity(
            provider_id="fixture",
            display_name="Fixture Subtitles",
            terms_url="https://example.com/terms",
            attribution=ProviderAttribution(text="Fixture data"),
            capabilities=AcquisitionProviderCapabilities(
                provider_id="fixture",
                quota_policy=quota,
                retry_policy=AcquisitionRetryPolicy(
                    max_attempts=retry_attempts,
                    initial_delay_seconds=retry_delay,
                    maximum_delay_seconds=max(retry_delay, 1),
                ),
            ),
        )

    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return self._identity

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        self.search_calls += 1
        if self.retryable_failures > 0:
            self.retryable_failures -= 1
            raise RetryableProviderError("temporary provider failure")
        if self.permanent_failure:
            raise InvalidInputError("permanent provider failure")
        candidate_id = f"file:{request.media.season or 0}:{request.media.episode or 0}"
        return SubtitleSearchResult(
            provider=self.identity,
            candidates=[
                SubtitleCandidate(
                    provider_id="fixture",
                    candidate_id=candidate_id,
                    language=request.language,
                    release_name=request.media.title,
                    file_name="subtitle.srt",
                    media_hash_match=True,
                )
            ],
        )

    def download(self, candidate: SubtitleCandidate, **kwargs: object) -> SubtitleDownloadResult:
        self.download_calls += 1
        if self.retryable_download_failures > 0:
            self.retryable_download_failures -= 1
            raise RetryableProviderError("uncertain download failure")
        return SubtitleDownloadResult(
            provider_id="fixture",
            candidate_id=candidate.candidate_id,
            file_name="subtitle.srt",
            media_type="application/x-subrip",
            content=self.content,
            attribution=self.identity.attribution,
            terms_url=self.identity.terms_url,
        )


def write_series(directory: Path, count: int = 2) -> None:
    for episode in range(1, count + 1):
        (directory / f"Show.S01E{episode:02d}.mkv").write_bytes(b"fixture")


def test_batch_publishes_legacy_downloads_as_utf8(tmp_path: Path) -> None:
    write_series(tmp_path)
    text = "1\n00:00:00,000 --> 00:00:01,000\nقطار از راه آمد.\n"
    provider = FixtureProvider(content=text.encode("windows-1256"))

    run = acquire_directory_subtitles(
        provider, tmp_path, language="fa", source_encoding=SubtitleDownloadEncoding.WINDOWS_1256
    )

    assert run.downloaded_count == 2
    for item in run.items:
        assert Path(item.output_paths[0]).read_bytes() == text.encode("utf-8")

    resumed_provider = FixtureProvider(permanent_failure=True)
    rerun = acquire_directory_subtitles(
        resumed_provider,
        tmp_path,
        language="fa",
        source_encoding=SubtitleDownloadEncoding.WINDOWS_1256,
    )

    assert rerun.completed_count == 2
    assert resumed_provider.search_calls == resumed_provider.download_calls == 0
    for item in rerun.items:
        assert Path(item.output_paths[0]).read_bytes() == text.encode("utf-8")


def test_batch_runner_downloads_series_and_writes_atomic_state(tmp_path: Path) -> None:
    write_series(tmp_path)
    provider = FixtureProvider()

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.downloaded_count == 2
    assert run.completed_count == 2
    assert run.failed_count == 0
    assert run.pending_count == 0
    assert provider.search_calls == 2
    assert provider.download_calls == 2
    assert (tmp_path / "Show.S01E01.fa.srt").is_file()
    state = Path(run.state_path)
    assert state.name == ".lingomux-acquire-fa.json"
    assert json.loads(state.read_text(encoding="utf-8"))["schema_version"] == 1
    assert not tuple(tmp_path.glob("*.lingomux.tmp.*"))


def test_batch_runner_skips_valid_outputs_on_rerun(tmp_path: Path) -> None:
    write_series(tmp_path)
    first_provider = FixtureProvider()
    acquire_directory_subtitles(first_provider, tmp_path, language="fa")
    second_provider = FixtureProvider()

    run = acquire_directory_subtitles(second_provider, tmp_path, language="fa")

    assert run.completed_count == 2
    assert run.downloaded_count == 0
    assert all(item.status == "accepted" for item in run.items)
    assert second_provider.search_calls == 0
    assert second_provider.download_calls == 0


def test_batch_runner_retries_when_recorded_output_was_removed(tmp_path: Path) -> None:
    write_series(tmp_path, count=1)
    acquire_directory_subtitles(FixtureProvider(), tmp_path, language="fa")
    (tmp_path / "Show.S01E01.fa.srt").unlink()
    provider = FixtureProvider()

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.downloaded_count == 1
    assert provider.download_calls == 1


def test_batch_runner_records_ambiguous_names_without_network(tmp_path: Path) -> None:
    (tmp_path / "Show.S01E01.720p.mkv").write_bytes(b"fixture")
    (tmp_path / "Show.S01E01.1080p.mp4").write_bytes(b"fixture")
    provider = FixtureProvider()

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.ambiguous_count == 2
    assert run.downloaded_count == 0
    assert provider.search_calls == 0
    assert provider.download_calls == 0


def test_batch_runner_checks_static_download_quota_before_network(tmp_path: Path) -> None:
    write_series(tmp_path)
    provider = FixtureProvider(downloads_per_day=1)

    with pytest.raises(InvalidInputError, match="allows 1 per day"):
        acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert provider.search_calls == 0
    assert not (tmp_path / ".lingomux-acquire-fa.json").exists()


def test_batch_runner_paces_static_search_quota(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    write_series(tmp_path)
    provider = FixtureProvider(search_requests_per_minute=60, downloads_per_day=2)
    delays: list[float] = []
    monkeypatch.setattr("lingomux.acquisition.batch_runner.time.sleep", delays.append)

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.downloaded_count == 2
    assert len(delays) == 1
    assert 0.9 <= delays[0] <= 1.0


def test_batch_runner_retries_retryable_provider_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    write_series(tmp_path, count=1)
    provider = FixtureProvider(
        retry_attempts=2,
        retry_delay=0.25,
        retryable_failures=1,
    )
    delays: list[float] = []
    monkeypatch.setattr("lingomux.acquisition.workflow.time.sleep", delays.append)

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.downloaded_count == 1
    assert run.items[0].attempt_count == 2
    assert provider.search_calls == 2
    assert delays == [0.25]


def test_batch_runner_does_not_multiply_download_retries(tmp_path: Path) -> None:
    write_series(tmp_path, count=1)
    provider = FixtureProvider(
        retry_attempts=3,
        retryable_download_failures=1,
    )

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.failed_count == 1
    assert provider.search_calls == 1
    assert provider.download_calls == 1
    assert not (tmp_path / "Show.S01E01.fa.srt").exists()


def test_batch_runner_records_permanent_failure_and_continues(tmp_path: Path) -> None:
    write_series(tmp_path)
    provider = FixtureProvider(permanent_failure=True)

    run = acquire_directory_subtitles(provider, tmp_path, language="fa")

    assert run.failed_count == 2
    assert run.pending_count == 0
    assert all("permanent provider failure" in (item.reason or "") for item in run.items)
    assert Path(run.state_path).is_file()


def test_batch_runner_rejects_corrupt_state_without_overwrite(tmp_path: Path) -> None:
    write_series(tmp_path, count=1)
    state = tmp_path / "state.json"
    state.write_text("not json", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="Cannot read batch state"):
        acquire_directory_subtitles(
            FixtureProvider(),
            tmp_path,
            language="fa",
            state_path=state,
        )

    assert state.read_text(encoding="utf-8") == "not json"


def test_batch_runner_rejects_state_from_another_scope(tmp_path: Path) -> None:
    write_series(tmp_path, count=1)
    run = acquire_directory_subtitles(FixtureProvider(), tmp_path, language="fa")
    state = Path(run.state_path)
    document = json.loads(state.read_text(encoding="utf-8"))
    document["provider_id"] = "other"
    state.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(InvalidInputError, match="different provider"):
        acquire_directory_subtitles(FixtureProvider(), tmp_path, language="fa")
