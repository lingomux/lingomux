from __future__ import annotations

import math
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.alignment.activity import (
    ActivityAlignment,
    align_activity_profiles,
    apply_activity_alignment,
    measure_wave_activity,
    require_activity_alignment,
    subtitle_activity,
)
from lingomux.errors import InvalidInputError, TranscriptionError, sanitize_external_text
from lingomux.languages import normalize_language_tag
from lingomux.media import probe_media
from lingomux.paths import FileIdentity, file_identity, prepare_output, promote_outputs
from lingomux.process import run_command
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
from lingomux.subtitles import lint_document, read_srt, write_srt
from lingomux.transcription.audio import build_audio_extraction_plan, select_audio_track


class AudioSyncReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    language: str
    audio_stream_index: int
    audio_track_language: str
    alignment: ActivityAlignment
    cue_count: int
    dropped_cue_count: int
    clipped_cue_count: int
    warning_count: int
    audio_active_ratio: float
    subtitle_active_ratio: float
    selection_reasons: tuple[str, ...]
    stages: tuple[StageRecord, ...] = ()


def synchronize_subtitle_to_audio(
    media: Path,
    subtitle: Path,
    *,
    output: Path,
    language: str = "und",
    audio_stream_index: int | None = None,
    window_us: int = 100_000,
    minimum_rms: float = 0.015,
    subtitle_padding_us: int = 100_000,
    search_us: int = 30_000_000,
    ambiguity_radius_us: int = 1_000_000,
    minimum_score: float = 0.45,
    minimum_margin: float = 0.05,
    overwrite: bool = False,
    stage_callback: StageRecordCallback | None = None,
) -> AudioSyncReport:
    journal = StageJournal(stage_callback)
    media_resource = StageResource(
        resource_id="source-media",
        role="source-media",
        kind=StageResourceKind.MEDIA,
    )
    subtitle_resource = StageResource(
        resource_id="source-subtitle",
        role="source-subtitle",
        kind=StageResourceKind.SUBTITLE,
        media_type="application/x-subrip",
    )
    aligned_resource = StageResource(
        resource_id="aligned-subtitle",
        role="aligned-subtitle",
        kind=StageResourceKind.SUBTITLE,
        media_type="application/x-subrip",
    )
    journal.start(
        StageKind.INSPECT,
        inputs=[media_resource, subtitle_resource],
    )
    try:
        if not math.isfinite(minimum_rms) or not 0 <= minimum_rms <= 1:
            raise InvalidInputError("Minimum audio RMS must be a finite number from 0 to 1")
        source_media = media.resolve()
        source_subtitle = subtitle.resolve()
        media_identity = file_identity(source_media)
        subtitle_identity = file_identity(source_subtitle)
        normalized_language = normalize_language_tag(language)
        document = read_srt(source_subtitle, language=normalized_language)
        media_report = probe_media(source_media)
        selection = select_audio_track(
            media_report,
            language=None if normalized_language == "und" else normalized_language,
            stream_index=audio_stream_index,
        )
        target = prepare_output(
            output,
            inputs=(source_media, source_subtitle),
            overwrite=overwrite,
            suffix=".srt",
        )
    except Exception as error:
        journal.fail(failure_from_exception(error))
        raise
    journal.complete(
        evidence=[
            StageEvidence(
                code="audio-track-selection",
                source="media inspection",
                summary="Audio and subtitle inputs were accepted for synchronization",
                resource_id="source-media",
                values=[
                    StageEvidenceValue(
                        name="audio-stream-index",
                        value=selection.stream_index,
                    ),
                    StageEvidenceValue(
                        name="audio-language",
                        value=sanitize_external_text(selection.language, limit=2_000) or "und",
                    ),
                    StageEvidenceValue(
                        name="cue-count",
                        value=len(document.cues),
                        unit="cues",
                    ),
                ],
            )
        ]
    )

    active_stage = StageKind.ALIGN
    journal.start(
        active_stage,
        inputs=[media_resource, subtitle_resource],
    )
    try:
        with tempfile.TemporaryDirectory(prefix="lingomux-audio-sync-") as temporary_directory:
            work = Path(temporary_directory)
            audio = work / "audio.wav"
            audio_plan = build_audio_extraction_plan(selection)
            run_command(audio_plan.ffmpeg_arguments(source_media, audio), timeout=3_600)
            audio_energy = measure_wave_activity(
                audio,
                window_us=window_us,
                minimum_rms=minimum_rms,
            )
            subtitle_profile = subtitle_activity(
                document,
                window_us=window_us,
                padding_us=subtitle_padding_us,
            )
            alignment = align_activity_profiles(
                audio_energy.activity,
                subtitle_profile,
                search_us=search_us,
                ambiguity_radius_us=ambiguity_radius_us,
            )
            require_activity_alignment(
                alignment,
                minimum_score=minimum_score,
                minimum_margin=minimum_margin,
            )
            synchronized = apply_activity_alignment(document, alignment)
            _require_source_identity(source_media, media_identity, label="media")
            _require_source_identity(source_subtitle, subtitle_identity, label="subtitle")
            if alignment.evaluated_offsets:
                journal.report(
                    current=alignment.evaluated_offsets,
                    total=alignment.evaluated_offsets,
                    unit="offsets",
                )
            journal.complete(
                outputs=[aligned_resource],
                evidence=[
                    StageEvidence(
                        code="audio-alignment",
                        source="audio activity matcher",
                        summary="Subtitle activity was aligned to the selected audio stream",
                        resource_id="aligned-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="offset",
                                value=alignment.offset_us,
                                unit="microseconds",
                            ),
                            StageEvidenceValue(name="score", value=alignment.score),
                            StageEvidenceValue(
                                name="confidence-margin",
                                value=alignment.confidence_margin,
                            ),
                            StageEvidenceValue(
                                name="evaluated-offsets",
                                value=alignment.evaluated_offsets,
                                unit="offsets",
                            ),
                            StageEvidenceValue(
                                name="dropped-cue-count",
                                value=synchronized.dropped_cue_count,
                                unit="cues",
                            ),
                            StageEvidenceValue(
                                name="clipped-cue-count",
                                value=synchronized.clipped_cue_count,
                                unit="cues",
                            ),
                        ],
                    )
                ],
            )

            active_stage = StageKind.LINT
            journal.start(active_stage, inputs=[aligned_resource])
            staged = write_srt(synchronized.document, work / "synchronized.srt")
            validated = read_srt(staged, language=synchronized.document.language)
            lint = lint_document(validated)
            if lint.error_count:
                raise TranscriptionError(
                    f"Audio synchronization produced {lint.error_count} blocking subtitle errors"
                )
            _require_source_identity(source_media, media_identity, label="media")
            _require_source_identity(source_subtitle, subtitle_identity, label="subtitle")
            journal.complete(
                evidence=[
                    StageEvidence(
                        code="aligned-subtitle-lint",
                        source="subtitle lint",
                        summary="Synchronized subtitle passed blocking checks",
                        resource_id="aligned-subtitle",
                        values=[
                            StageEvidenceValue(
                                name="cue-count",
                                value=len(validated.cues),
                                unit="cues",
                            ),
                            StageEvidenceValue(
                                name="warning-count",
                                value=lint.warning_count,
                                unit="warnings",
                            ),
                        ],
                    )
                ]
            )

            active_stage = StageKind.PUBLISH
            journal.start(active_stage, inputs=[aligned_resource])
            published_resource = StageResource(
                resource_id="published-subtitle",
                role="subtitle-output",
                kind=StageResourceKind.SUBTITLE,
                media_type="application/x-subrip",
                size_bytes=staged.stat().st_size,
            )
            promote_outputs(((staged, target),), overwrite=overwrite)
            journal.complete(outputs=[published_resource])
    except Exception as error:
        if journal.active is not None:
            journal.fail(failure_from_exception(error))
        raise

    return AudioSyncReport(
        output=str(target),
        language=validated.language,
        audio_stream_index=selection.stream_index,
        audio_track_language=selection.language,
        alignment=alignment,
        cue_count=len(validated.cues),
        dropped_cue_count=synchronized.dropped_cue_count,
        clipped_cue_count=synchronized.clipped_cue_count,
        warning_count=lint.warning_count,
        audio_active_ratio=audio_energy.activity.active_ratio,
        subtitle_active_ratio=subtitle_profile.active_ratio,
        selection_reasons=selection.reasons,
        stages=journal.records,
    )


def _require_source_identity(
    source: Path,
    expected: FileIdentity,
    *,
    label: str,
) -> None:
    try:
        current = file_identity(source)
    except InvalidInputError as error:
        raise InvalidInputError(f"Source {label} changed during audio synchronization") from error
    if current != expected:
        raise InvalidInputError(f"Source {label} changed during audio synchronization")
