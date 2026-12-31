from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError
from lingomux.languages import languages_match, normalize_language_tag
from lingomux.media.models import MediaReport, StreamInfo

COMMENTARY_TITLE_TERMS = (
    "commentary",
    "director comments",
    "producer comments",
)
DESCRIPTION_TITLE_TERMS = (
    "audio description",
    "audio described",
    "descriptive audio",
)


class AudioTrackSelection(BaseModel):
    model_config = ConfigDict(frozen=True)

    stream_index: int
    language: str
    title: str | None
    score: int
    reasons: tuple[str, ...]


class AudioExtractionPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stream_index: int
    channels: int = 1
    sample_rate_hz: int = 16_000
    codec: str = "pcm_s16le"
    normalization: str = "none"

    def ffmpeg_arguments(self, media: Path, output: Path) -> tuple[str | Path, ...]:
        return (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            media,
            "-map",
            f"0:{self.stream_index}",
            "-vn",
            "-ac",
            str(self.channels),
            "-ar",
            str(self.sample_rate_hz),
            "-c:a",
            self.codec,
            output,
        )


def build_audio_extraction_plan(selection: AudioTrackSelection) -> AudioExtractionPlan:
    return AudioExtractionPlan(stream_index=selection.stream_index)


def select_audio_track(
    report: MediaReport,
    *,
    language: str | None = None,
    stream_index: int | None = None,
) -> AudioTrackSelection:
    audio_streams = report.streams_of_type("audio")
    requested_language = normalize_language_tag(language) if language else None

    if stream_index is not None:
        selected = next((stream for stream in report.streams if stream.index == stream_index), None)
        if selected is None:
            raise InvalidInputError(f"Audio stream {stream_index} does not exist")
        if selected.kind != "audio":
            raise InvalidInputError(f"Stream {stream_index} is {selected.kind}, not audio")
        return _selection(selected, requested_language=requested_language, explicit=True)

    if not audio_streams:
        raise InvalidInputError("Media contains no audio streams")

    candidates = audio_streams
    if requested_language is not None:
        candidates = [
            stream
            for stream in audio_streams
            if languages_match(stream.language, requested_language)
        ]
        if not candidates:
            raise InvalidInputError(
                f"No audio stream matches requested language {requested_language}"
            )

    selections = [
        _selection(stream, requested_language=requested_language, explicit=False)
        for stream in candidates
    ]
    best_score = max(item.score for item in selections)
    best = sorted(
        (item for item in selections if item.score == best_score),
        key=lambda item: item.stream_index,
    )
    if len(best) > 1:
        indexes = ", ".join(str(item.stream_index) for item in best)
        raise InvalidInputError(f"Audio streams {indexes} are equally suitable; pass --audio-track")
    return best[0]


def _selection(
    stream: StreamInfo,
    *,
    requested_language: str | None,
    explicit: bool,
) -> AudioTrackSelection:
    score = 0
    reasons: list[str] = []
    if explicit:
        score += 1_000
        reasons.append("explicit stream override")
    if requested_language is not None and languages_match(stream.language, requested_language):
        score += 100
        reasons.append(f"matches requested language {requested_language}")
    if stream.is_default:
        score += 20
        reasons.append("default audio track")
    if stream.disposition.get("original", 0) == 1:
        score += 10
        reasons.append("marked as original audio")
    if stream.disposition.get("comment", 0) == 1:
        score -= 100
        reasons.append("commentary disposition penalty")
    if stream.disposition.get("visual_impaired", 0) == 1:
        score -= 80
        reasons.append("audio description disposition penalty")

    normalized_title = (stream.title or "").casefold()
    if any(term in normalized_title for term in COMMENTARY_TITLE_TERMS):
        score -= 100
        reasons.append("commentary title penalty")
    if any(term in normalized_title for term in DESCRIPTION_TITLE_TERMS):
        score -= 80
        reasons.append("audio description title penalty")
    return AudioTrackSelection(
        stream_index=stream.index,
        language=stream.language,
        title=stream.title,
        score=score,
        reasons=tuple(reasons),
    )
