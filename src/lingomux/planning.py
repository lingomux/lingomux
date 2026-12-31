from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, field_serializer

from lingomux.errors import InvalidInputError
from lingomux.languages import languages_match, normalize_language_tag, normalize_translation_target
from lingomux.media import probe_media
from lingomux.media.extract import TEXT_SUBTITLE_CODECS
from lingomux.media.models import StreamInfo
from lingomux.subtitles import SubtitleSubtype, infer_subtitle_subtype

MATROSKA_STREAM_COPY_INCOMPATIBLE_SUBTITLE_CODECS = frozenset({"mov_text"})


class PlanStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    detail: str
    status: Literal["ready", "planned", "skipped"]
    network: bool = False
    encodes_media: bool = False


def _freeze_plan_steps(value: Sequence[PlanStep]) -> Sequence[PlanStep]:
    return tuple(value)


ImmutablePlanSteps = Annotated[Sequence[PlanStep], AfterValidator(_freeze_plan_steps)]


class PipelinePlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    media: str
    target_language: str
    source_kind: str
    source_stream_index: int | None = None
    source_language: str | None = None
    source_subtype: SubtitleSubtype | None = None
    target_subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE
    output: str | None = None
    already_present: bool = False
    ready_to_run: bool
    steps: ImmutablePlanSteps

    @field_serializer("steps")
    def serialize_steps(self, value: Sequence[PlanStep]) -> list[PlanStep]:
        return list(value)


def plan_pipeline(
    media: Path,
    *,
    target_language: str,
    source_language: str | None = None,
    source_stream_index: int | None = None,
    target_subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
) -> PipelinePlan:
    report = probe_media(media)
    target = normalize_translation_target(target_language)
    requested_source = normalize_language_tag(source_language) if source_language else None
    subtitle_streams = report.streams_of_type("subtitle")
    text_streams = [stream for stream in subtitle_streams if stream.codec in TEXT_SUBTITLE_CODECS]
    target_stream = next(
        (
            stream
            for stream in subtitle_streams
            if languages_match(stream.language, target)
            and infer_subtitle_subtype(stream) is target_subtype
        ),
        None,
    )
    inspect_step = PlanStep(
        name="inspect",
        detail=f"Read {len(report.streams)} streams and {len(report.chapters)} chapters",
        status="ready",
    )
    if target_stream is not None:
        text_target = target_stream.codec in TEXT_SUBTITLE_CODECS
        validate_detail = (
            f"Check existing target subtitle stream {target_stream.index}"
            if text_target
            else (
                f"Existing target subtitle stream {target_stream.index} uses "
                f"{target_stream.codec} bitmap images"
            )
        )
        return PipelinePlan(
            media=report.path,
            target_language=target,
            source_kind="embedded-target",
            source_stream_index=target_stream.index,
            source_language=target,
            source_subtype=infer_subtitle_subtype(target_stream),
            target_subtype=target_subtype,
            already_present=True,
            ready_to_run=False,
            steps=[
                inspect_step,
                PlanStep(
                    name="validate",
                    detail=validate_detail,
                    status="planned",
                ),
                PlanStep(
                    name="mux",
                    detail="No new track is needed",
                    status="skipped",
                ),
            ],
        )

    source_stream = _select_source(
        report.streams,
        text_streams,
        requested_source,
        source_stream_index,
    )
    output = _default_output(Path(report.path), target)
    if source_stream is not None:
        source_tag = requested_source or _normalized_stream_language(source_stream)
        source_subtype = infer_subtitle_subtype(source_stream)
        incompatible_streams = [
            stream
            for stream in report.streams_of_type("subtitle")
            if stream.codec in MATROSKA_STREAM_COPY_INCOMPATIBLE_SUBTITLE_CODECS
        ]
        can_stream_copy = not incompatible_streams
        if can_stream_copy:
            mux_detail = "Add a selectable Matroska track with video and audio stream copy"
        else:
            rendered = ", ".join(
                f"stream {stream.index} ({stream.codec})" for stream in incompatible_streams
            )
            mux_detail = f"Convert {rendered} before Matroska packaging"
        return PipelinePlan(
            media=report.path,
            target_language=target,
            source_kind="embedded-text",
            source_stream_index=source_stream.index,
            source_language=source_tag,
            source_subtype=source_subtype,
            target_subtype=target_subtype,
            output=str(output),
            ready_to_run=can_stream_copy,
            steps=[
                inspect_step,
                PlanStep(
                    name="extract",
                    detail=(
                        f"Extract {source_subtype.value} text subtitle stream "
                        f"{source_stream.index} as UTF-8 SRT"
                    ),
                    status="ready",
                ),
                PlanStep(
                    name="translate",
                    detail=f"Translate gap-bounded cue batches from {source_tag} to {target}",
                    status="ready",
                    network=True,
                ),
                PlanStep(
                    name="validate",
                    detail=f"Apply timing and {target} language checks",
                    status="ready",
                ),
                PlanStep(
                    name="mux",
                    detail=mux_detail,
                    status="ready" if can_stream_copy else "planned",
                ),
                PlanStep(
                    name="verify",
                    detail="Check stream inventory, metadata, packet hashes, and decoding",
                    status="ready" if can_stream_copy else "planned",
                ),
            ],
        )

    return PipelinePlan(
        media=report.path,
        target_language=target,
        source_kind="speech-recognition",
        source_language=requested_source,
        target_subtype=target_subtype,
        output=str(output),
        ready_to_run=False,
        steps=[
            inspect_step,
            PlanStep(
                name="transcribe",
                detail="Create source SRT from the selected audio with installed Whisper",
                status="ready",
            ),
            PlanStep(
                name="translate",
                detail=f"Translate gap-bounded cue batches to {target}",
                status="ready",
                network=True,
            ),
            PlanStep(
                name="validate",
                detail=f"Apply timing and {target} language checks",
                status="ready",
            ),
            PlanStep(
                name="mux",
                detail="Add a selectable Matroska track with video and audio stream copy",
                status="ready",
            ),
            PlanStep(
                name="verify",
                detail="Check stream inventory, metadata, packet hashes, and decoding",
                status="ready",
            ),
        ],
    )


def _select_source(
    all_streams: Sequence[StreamInfo],
    text_streams: Sequence[StreamInfo],
    requested_language: str | None,
    requested_index: int | None,
) -> StreamInfo | None:
    if requested_index is not None:
        selected = next((stream for stream in all_streams if stream.index == requested_index), None)
        if selected is None:
            raise InvalidInputError(f"Source stream {requested_index} does not exist")
        if selected.kind != "subtitle":
            raise InvalidInputError(
                f"Source stream {requested_index} is {selected.kind}, not a subtitle"
            )
        if selected.codec not in TEXT_SUBTITLE_CODECS:
            raise InvalidInputError(
                f"Source stream {requested_index} uses {selected.codec}, which requires OCR"
            )
        return selected

    candidates = text_streams
    if requested_language:
        candidates = [
            stream
            for stream in text_streams
            if languages_match(stream.language, requested_language)
        ]
    candidates = [
        stream
        for stream in candidates
        if infer_subtitle_subtype(stream)
        in {SubtitleSubtype.FULL_DIALOGUE, SubtitleSubtype.SDH, SubtitleSubtype.UNKNOWN}
    ]
    if not candidates:
        return None
    scored = [(stream, _source_score(stream, requested_language)) for stream in candidates]
    best_score = max(score for _, score in scored)
    best_streams = [stream for stream, score in scored if score == best_score]
    if len(best_streams) > 1:
        indexes = ", ".join(str(stream.index) for stream in best_streams)
        raise InvalidInputError(
            f"Source subtitle selection is ambiguous between streams {indexes}; pass --source-track"
        )
    return best_streams[0]


def _source_score(stream: StreamInfo, requested_language: str | None) -> int:
    subtype_score = {
        SubtitleSubtype.FULL_DIALOGUE: 100,
        SubtitleSubtype.SDH: 70,
        SubtitleSubtype.UNKNOWN: 30,
    }.get(infer_subtitle_subtype(stream), -100)
    codec_score = {
        "subrip": 20,
        "text": 20,
        "webvtt": 20,
        "ass": 15,
        "ssa": 15,
        "mov_text": 10,
        "eia_608": 5,
    }.get(stream.codec, 0)
    default_score = 15 if stream.is_default else 0
    language_score = _source_language_score(stream, requested_language)
    title_words = set(re.split(r"\W+", (stream.title or "").casefold()))
    title_score = 10 if title_words.intersection({"complete", "dialogue", "full"}) else 0
    return subtype_score + codec_score + default_score + language_score + title_score


def _source_language_score(stream: StreamInfo, requested_language: str | None) -> int:
    try:
        language = normalize_language_tag(stream.language)
    except InvalidInputError:
        return -20
    if requested_language is None:
        return 0 if language == "und" else 10
    if language == requested_language:
        return 30
    return 20 if languages_match(language, requested_language) else -100


def _normalized_stream_language(stream: StreamInfo) -> str:
    try:
        return normalize_language_tag(stream.language)
    except InvalidInputError:
        return stream.language


def _default_output(media: Path, target_language: str) -> Path:
    safe_language = target_language.replace("-", ".")
    return media.with_name(f"{media.stem}.{safe_language}.mkv")
