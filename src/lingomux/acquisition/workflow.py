from __future__ import annotations

import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.acquisition.download import (
    SubtitleDownloadPolicy,
    prepare_subtitle_download,
    write_subtitle_download,
)
from lingomux.acquisition.provider import (
    AcquisitionRequestLimits,
    SubtitleAcquisitionProvider,
)
from lingomux.acquisition.search import search_media_subtitles
from lingomux.acquisition.selection import select_download_candidate
from lingomux.alignment import AudioSyncReport, synchronize_subtitle_to_audio
from lingomux.errors import InvalidInputError
from lingomux.subtitles import SubtitleSubtype


class SubtitleAcquisitionReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    provider_id: str
    provider_name: str
    candidate_id: str
    source_file_name: str
    archive_member: str | None = None
    downloaded_bytes: int = Field(gt=0)
    candidate_count: int = Field(ge=0)
    media_hash_match: bool
    synchronized: bool
    sync_report: AudioSyncReport | None = None


def acquire_media_subtitle(
    provider: SubtitleAcquisitionProvider,
    media: Path,
    *,
    language: str,
    output: Path | None = None,
    output_directory: Path | None = None,
    title: str | None = None,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
    candidate_id: str | None = None,
    allow_tied_best: bool = False,
    archive_member: str | None = None,
    limits: AcquisitionRequestLimits | None = None,
    sync_audio: bool = False,
    audio_stream_index: int | None = None,
    audio_search_us: int = 30_000_000,
    minimum_sync_score: float = 0.45,
    minimum_sync_margin: float = 0.05,
    overwrite: bool = False,
) -> SubtitleAcquisitionReport:
    if output is not None and output_directory is not None:
        raise InvalidInputError("Pass either output or output_directory, not both")
    target_directory: Path | None = None
    if output_directory is not None:
        target_directory = output_directory.resolve()
        if not target_directory.is_dir():
            raise InvalidInputError(f"Subtitle output directory does not exist: {target_directory}")
    request_limits = limits or AcquisitionRequestLimits()
    search = search_media_subtitles(
        provider,
        media,
        language=language,
        title=title,
        year=year,
        season=season,
        episode=episode,
        subtype=subtype,
        limits=request_limits,
    )
    candidate = select_download_candidate(
        search.ranking,
        candidate_id=candidate_id,
        allow_tied_best=allow_tied_best,
    )
    downloaded = provider.download(candidate, limits=request_limits)
    download_policy = SubtitleDownloadPolicy(
        maximum_download_bytes=request_limits.max_download_bytes
    )
    sync_report: AudioSyncReport | None = None

    with tempfile.TemporaryDirectory(prefix="lingomux-acquire-") as temporary_directory:
        prepared = prepare_subtitle_download(
            downloaded,
            Path(temporary_directory),
            archive_member=archive_member,
            policy=download_policy,
        )
        selected_download = prepared.result
        source_suffix = Path(selected_download.file_name).suffix.casefold()
        default_name = f"{media.stem}.{search.request.language}{source_suffix}"
        target = output or (
            target_directory / default_name
            if target_directory is not None
            else media.with_name(default_name)
        )
        if sync_audio:
            if source_suffix != ".srt":
                raise InvalidInputError("Audio synchronization requires a downloaded SRT file")
            if target.suffix.casefold() != ".srt":
                raise InvalidInputError("Audio-synchronized output must use the .srt extension")
            staged_download = Path(temporary_directory) / selected_download.file_name
            written_download = write_subtitle_download(
                selected_download,
                staged_download,
                policy=download_policy,
            )
            sync_report = synchronize_subtitle_to_audio(
                media,
                written_download,
                output=target,
                language=search.request.language,
                audio_stream_index=audio_stream_index,
                search_us=audio_search_us,
                minimum_score=minimum_sync_score,
                minimum_margin=minimum_sync_margin,
                overwrite=overwrite,
            )
            written = Path(sync_report.output)
        else:
            written = write_subtitle_download(
                selected_download,
                target,
                overwrite=overwrite,
                policy=download_policy,
            )

    return SubtitleAcquisitionReport(
        output=str(written),
        provider_id=search.result.provider.provider_id,
        provider_name=search.result.provider.display_name,
        candidate_id=candidate.candidate_id,
        source_file_name=downloaded.file_name,
        archive_member=prepared.archive_member,
        downloaded_bytes=downloaded.size_bytes,
        candidate_count=len(search.ranking.ranked),
        media_hash_match=candidate.media_hash_match,
        synchronized=sync_report is not None,
        sync_report=sync_report,
    )
