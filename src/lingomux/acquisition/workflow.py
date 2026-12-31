from __future__ import annotations

import tempfile
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from lingomux.acquisition.download import (
    SubtitleDownloadEncoding,
    SubtitleDownloadPolicy,
    prepare_subtitle_download,
    write_subtitle_download,
)
from lingomux.acquisition.provider import (
    AcquisitionRequestLimits,
    SubtitleAcquisitionProvider,
)
from lingomux.acquisition.search import SubtitleProviderSearchReport, search_media_subtitles
from lingomux.acquisition.selection import select_download_candidate
from lingomux.alignment import AudioSyncReport, synchronize_subtitle_to_audio
from lingomux.errors import InvalidInputError, RetryableProviderError, sanitize_external_text
from lingomux.paths import (
    FileIdentity,
    file_identity,
    prepare_output,
    promote_outputs,
    temporary_sibling,
)
from lingomux.stage_journal import StageJournal, StageRecordCallback
from lingomux.stages import (
    StageEvidence,
    StageEvidenceValue,
    StageKind,
    StageRecord,
    StageResource,
    StageResourceKind,
    failure_from_exception,
)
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
    search_attempt_count: int = Field(default=1, ge=1, le=10)
    media_hash_match: bool
    synchronized: bool
    sync_report: AudioSyncReport | None = None
    stages: tuple[StageRecord, ...] = ()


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
    source_encoding: SubtitleDownloadEncoding = SubtitleDownloadEncoding.UTF8,
    sync_audio: bool = False,
    audio_stream_index: int | None = None,
    audio_search_us: int = 30_000_000,
    minimum_sync_score: float = 0.45,
    minimum_sync_margin: float = 0.05,
    overwrite: bool = False,
    stage_callback: StageRecordCallback | None = None,
) -> SubtitleAcquisitionReport:
    journal = StageJournal(stage_callback)
    source_resource = StageResource(
        resource_id="source-media",
        role="source",
        kind=StageResourceKind.MEDIA,
    )
    journal.start(StageKind.INSPECT, inputs=[source_resource])
    try:
        if output is not None and output_directory is not None:
            raise InvalidInputError("Pass either output or output_directory, not both")
        target_directory: Path | None = None
        if output_directory is not None:
            target_directory = output_directory.resolve()
            if not target_directory.is_dir():
                raise InvalidInputError(
                    f"Subtitle output directory does not exist: {target_directory}"
                )
        source = media.resolve()
        source_identity = file_identity(source)
        request_limits = limits or AcquisitionRequestLimits()
    except Exception as error:
        journal.fail(failure_from_exception(error))
        raise
    journal.complete(
        evidence=[
            StageEvidence(
                code="acquisition-request",
                source="acquisition workflow",
                summary="Subtitle acquisition inputs were accepted",
                resource_id="source-media",
                values=[
                    StageEvidenceValue(name="sync-audio", value=sync_audio),
                ],
            )
        ]
    )

    acquired_resource: StageResource | None = None
    aligned_resource: StageResource | None = None
    staged_target: Path | None = None
    sync_report: AudioSyncReport | None = None
    journal.start(StageKind.ACQUIRE, inputs=[source_resource])
    try:
        with tempfile.TemporaryDirectory(prefix="lingomux-acquire-") as temporary_directory:
            work = Path(temporary_directory)
            search, search_attempt_count = _search_media_subtitles_with_retry(
                provider,
                source,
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
                maximum_download_bytes=request_limits.max_download_bytes,
                source_encoding=source_encoding,
            )
            prepared = prepare_subtitle_download(
                downloaded,
                work,
                archive_member=archive_member,
                policy=download_policy,
            )
            publication_policy = SubtitleDownloadPolicy(
                maximum_download_bytes=request_limits.max_download_bytes,
            )
            selected_download = prepared.result
            source_suffix = Path(selected_download.file_name).suffix.casefold()
            default_name = f"{source.stem}.{search.request.language}{source_suffix}"
            requested_target = output or (
                target_directory / default_name
                if target_directory is not None
                else source.with_name(default_name)
            )
            if sync_audio and source_suffix != ".srt":
                raise InvalidInputError("Audio synchronization requires a downloaded SRT file")
            if sync_audio and requested_target.suffix.casefold() != ".srt":
                raise InvalidInputError("Audio-synchronized output must use the .srt extension")
            target = prepare_output(
                requested_target,
                inputs=(source,),
                overwrite=overwrite,
            )
            staged_target = temporary_sibling(target)
            staged_download = write_subtitle_download(
                selected_download,
                work / f"downloaded{source_suffix}",
                policy=publication_policy,
            )
            _require_source_identity(source, source_identity)
            acquired_resource = StageResource(
                resource_id="acquired-subtitle",
                role="acquired-subtitle",
                kind=StageResourceKind.SUBTITLE,
                media_type=selected_download.media_type,
                size_bytes=staged_download.stat().st_size,
            )
            journal.complete(
                outputs=[acquired_resource],
                evidence=[
                    StageEvidence(
                        code="candidate-selection",
                        source="subtitle acquisition",
                        summary="The selected provider candidate passed download checks",
                        resource_id="acquired-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="provider-id",
                                value=search.result.provider.provider_id,
                            ),
                            StageEvidenceValue(
                                name="provider-name",
                                value=sanitize_external_text(
                                    search.result.provider.display_name,
                                    limit=2_000,
                                )
                                or "unnamed-provider",
                            ),
                            StageEvidenceValue(
                                name="candidate-id",
                                value=candidate.candidate_id,
                            ),
                            StageEvidenceValue(
                                name="candidate-count",
                                value=len(search.ranking.ranked),
                                unit="candidates",
                            ),
                            StageEvidenceValue(
                                name="search-attempts",
                                value=search_attempt_count,
                                unit="attempts",
                            ),
                            StageEvidenceValue(
                                name="media-hash-match",
                                value=candidate.media_hash_match,
                            ),
                            StageEvidenceValue(
                                name="downloaded-bytes",
                                value=downloaded.size_bytes,
                                unit="bytes",
                            ),
                        ],
                    )
                ],
            )

            if sync_audio:
                journal.start(
                    StageKind.ALIGN,
                    inputs=[source_resource, acquired_resource],
                )
                sync_report = synchronize_subtitle_to_audio(
                    source,
                    staged_download,
                    output=staged_target,
                    language=search.request.language,
                    audio_stream_index=audio_stream_index,
                    search_us=audio_search_us,
                    minimum_score=minimum_sync_score,
                    minimum_margin=minimum_sync_margin,
                )
                _require_source_identity(source, source_identity)
                aligned_resource = StageResource(
                    resource_id="aligned-subtitle",
                    role="aligned-subtitle",
                    kind=StageResourceKind.SUBTITLE,
                    media_type="application/x-subrip",
                    size_bytes=staged_target.stat().st_size,
                )
                journal.complete(
                    outputs=[aligned_resource],
                    evidence=[
                        StageEvidence(
                            code="audio-alignment",
                            source="audio synchronizer",
                            summary="Downloaded subtitle passed audio synchronization checks",
                            resource_id="aligned-subtitle",
                            values=[
                                StageEvidenceValue(
                                    name="audio-stream-index",
                                    value=sync_report.audio_stream_index,
                                ),
                                StageEvidenceValue(
                                    name="offset",
                                    value=sync_report.alignment.offset_us,
                                    unit="microseconds",
                                ),
                                StageEvidenceValue(
                                    name="score",
                                    value=sync_report.alignment.score,
                                ),
                                StageEvidenceValue(
                                    name="confidence-margin",
                                    value=sync_report.alignment.confidence_margin,
                                ),
                                StageEvidenceValue(
                                    name="warning-count",
                                    value=sync_report.warning_count,
                                    unit="warnings",
                                ),
                            ],
                        )
                    ],
                )
                publish_input = aligned_resource
            else:
                journal.skip(
                    StageKind.ALIGN,
                    inputs=[acquired_resource],
                    evidence=[
                        StageEvidence(
                            code="alignment-not-requested",
                            source="acquisition workflow",
                            summary="Audio synchronization was not requested",
                            resource_id="acquired-subtitle",
                        )
                    ],
                )
                publish_input = acquired_resource

            journal.start(StageKind.PUBLISH, inputs=[publish_input])
            if sync_report is None:
                write_subtitle_download(
                    selected_download,
                    staged_target,
                    policy=publication_policy,
                )
            _require_source_identity(source, source_identity)
            published_resource = StageResource(
                resource_id="published-subtitle",
                role="subtitle-output",
                kind=StageResourceKind.SUBTITLE,
                media_type=selected_download.media_type,
                size_bytes=staged_target.stat().st_size,
            )
            promote_outputs(((staged_target, target),), overwrite=overwrite)
            journal.complete(outputs=[published_resource])
    except Exception as error:
        if journal.active is not None:
            journal.fail(failure_from_exception(error))
        raise
    finally:
        if staged_target is not None:
            staged_target.unlink(missing_ok=True)

    final_sync_report = (
        sync_report.model_copy(update={"output": str(target)}) if sync_report is not None else None
    )
    return SubtitleAcquisitionReport(
        output=str(target),
        provider_id=search.result.provider.provider_id,
        provider_name=search.result.provider.display_name,
        candidate_id=candidate.candidate_id,
        source_file_name=downloaded.file_name,
        archive_member=prepared.archive_member,
        downloaded_bytes=downloaded.size_bytes,
        candidate_count=len(search.ranking.ranked),
        search_attempt_count=search_attempt_count,
        media_hash_match=candidate.media_hash_match,
        synchronized=final_sync_report is not None,
        sync_report=final_sync_report,
        stages=journal.records,
    )


def _search_media_subtitles_with_retry(
    provider: SubtitleAcquisitionProvider,
    media: Path,
    *,
    language: str,
    title: str | None,
    year: int | None,
    season: int | None,
    episode: int | None,
    subtype: SubtitleSubtype,
    limits: AcquisitionRequestLimits,
) -> tuple[SubtitleProviderSearchReport, int]:
    retry = provider.identity.capabilities.retry_policy
    delay = retry.initial_delay_seconds
    for attempt in range(1, retry.max_attempts + 1):
        try:
            report = search_media_subtitles(
                provider,
                media,
                language=language,
                title=title,
                year=year,
                season=season,
                episode=episode,
                subtype=subtype,
                limits=limits,
            )
        except RetryableProviderError:
            if attempt == retry.max_attempts:
                raise
            if delay > 0:
                time.sleep(delay)
            delay = min(retry.maximum_delay_seconds, delay * 2)
            continue
        return report, attempt
    raise AssertionError("acquisition search retry loop did not return or raise")


def _require_source_identity(source: Path, expected: FileIdentity) -> None:
    try:
        current = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError("Source media changed during subtitle acquisition") from error
    if current != expected:
        raise InvalidInputError("Source media changed during subtitle acquisition")
