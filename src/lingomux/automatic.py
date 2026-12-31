from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from lingomux.acquisition import (
    AcquisitionRequestLimits,
    SubtitleAcquisitionProvider,
    acquire_media_subtitle,
)
from lingomux.errors import InvalidInputError, LingoMuxError, TranslationPairUnavailableError
from lingomux.languages import languages_match, normalize_language_tag
from lingomux.media import (
    BurnResult,
    burn_subtitle,
    extract_subtitle,
    probe_media,
    select_automatic_video_encoder,
)
from lingomux.media.extract import TEXT_SUBTITLE_CODECS
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.model_records import ModelRecord, require_selected_model
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles import (
    AssStyle,
    SubtitleMediaFit,
    SubtitleSubtype,
    assess_subtitle_fit,
    infer_subtitle_subtype,
    read_subtitle,
    write_srt,
)
from lingomux.transcription import (
    transcribe_media_with_faster_whisper,
    transcribe_media_with_whisper,
)
from lingomux.transcription.discovery import discover_python_module
from lingomux.translation import (
    TranslationProvider,
    TranslationSettings,
    check_translation_integrity,
    translate_document,
)

SUPPORTED_SIDECAR_SUFFIXES = frozenset({".ass", ".srt", ".ssa", ".vtt"})
REJECTED_SIDECAR_WORDS = frozenset({"commentary", "forced", "karaoke", "lyrics", "signs"})
CHECKED_SIDECAR_WORDS = frozenset({"checked", "clean", "cleaned", "reviewed"})
LANGUAGE_NAME_ALIASES: dict[str, frozenset[str]] = {
    "ar": frozenset({"arabic"}),
    "fa": frozenset({"farsi", "persian"}),
    "he": frozenset({"hebrew"}),
    "ur": frozenset({"urdu"}),
}
FASTER_AUTO_MODELS: tuple[tuple[str, str], ...] = (
    ("large-v3-turbo", "mobiuslabsgmbh/faster-whisper-large-v3-turbo"),
    ("large-v3", "Systran/faster-whisper-large-v3"),
    ("medium", "Systran/faster-whisper-medium"),
    ("small", "Systran/faster-whisper-small"),
    ("base", "Systran/faster-whisper-base"),
    ("tiny", "Systran/faster-whisper-tiny"),
)
OPENAI_AUTO_MODELS = ("turbo", "large-v3", "medium", "small", "base", "tiny")

SubtitleProviderFactory = Callable[[], SubtitleAcquisitionProvider]
TranslationProviderFactory = Callable[[], TranslationProvider]
AutomaticSubtitleSource = Literal[
    "explicit", "local", "embedded", "provider", "translated", "transcribed"
]


class AutomaticSubtitleSelection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: AutomaticSubtitleSource
    detail: str
    stream_index: int | None = None
    provider_id: str | None = None
    candidate_id: str | None = None
    media_hash_match: bool | None = None
    synchronized: bool = False
    translated_from: str | None = None
    translation_provider: str | None = None
    transcription_engine: str | None = None
    transcription_model: str | None = None


class AutomaticBurnTimings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    inspection_seconds: float = Field(ge=0)
    subtitle_seconds: float = Field(ge=0)
    encoder_probe_seconds: float = Field(ge=0)
    encoding_seconds: float = Field(ge=0)
    total_seconds: float = Field(ge=0)


class AutomaticBurnResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    language: str
    selection: AutomaticSubtitleSelection
    subtitle_fit: SubtitleMediaFit
    saved_subtitle: str | None = None
    burn: BurnResult
    timings: AutomaticBurnTimings


def find_local_subtitle(media: Path, *, language: str) -> Path | None:
    """Find the best language-tagged subtitle beside a media file."""
    ranked = _rank_local_subtitles(media, language=language)
    return ranked[0] if ranked else None


def _rank_local_subtitles(media: Path, *, language: str) -> list[Path]:
    source = media.resolve()
    target = normalize_language_tag(language)
    try:
        candidates = [
            path
            for path in source.parent.iterdir()
            if path.is_file() and path.suffix.casefold() in SUPPORTED_SIDECAR_SUFFIXES
        ]
    except OSError as error:
        raise InvalidInputError(f"Cannot inspect subtitle directory: {source.parent}") from error

    ranked: list[tuple[int, str, Path]] = []
    for path in candidates:
        score = _sidecar_score(path, media_stem=source.stem, target_language=target)
        if score is not None:
            ranked.append((score, path.name.casefold(), path.resolve()))
    if not ranked:
        return []
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in ranked]


def select_embedded_subtitle(report: MediaReport, *, language: str) -> StreamInfo | None:
    """Select a full text subtitle track in the requested language."""
    target = normalize_language_tag(language)
    candidates = [
        stream
        for stream in report.streams_of_type("subtitle")
        if stream.codec in TEXT_SUBTITLE_CODECS
        and languages_match(stream.language, target)
        and infer_subtitle_subtype(stream)
        in {SubtitleSubtype.FULL_DIALOGUE, SubtitleSubtype.SDH, SubtitleSubtype.UNKNOWN}
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda stream: (_embedded_score(stream), -stream.index))


def burn_automatically(
    media: Path,
    *,
    language: str,
    subtitle: Path | None = None,
    output: Path | None = None,
    provider_factory: SubtitleProviderFactory | None = None,
    translation_provider_factory: TranslationProviderFactory | None = None,
    source_language: str | None = None,
    whisper_fallback: bool = False,
    speech_engine: Literal["auto", "whisper", "faster-whisper"] = "auto",
    whisper_model: str = "auto",
    whisper_model_directory: Path | None = None,
    whisper_device: str | None = None,
    whisper_threads: int = 0,
    faster_compute_type: str = "default",
    allow_model_download: bool = False,
    model_records: Sequence[ModelRecord] = (),
    search_local: bool = True,
    search_embedded: bool = True,
    title: str | None = None,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    request_limits: AcquisitionRequestLimits | None = None,
    save_provider_subtitle: bool = True,
    sync_audio: bool = False,
    audio_stream_index: int | None = None,
    audio_search_us: int = 30_000_000,
    minimum_sync_score: float = 0.45,
    minimum_sync_margin: float = 0.05,
    video_stream_index: int | None = None,
    style: AssStyle | None = None,
    fonts_directory: Path | None = None,
    video_encoder: str = "auto",
    audio_encoder: str = "auto",
    audio_bit_rate: str = "192k",
    preset: str | None = None,
    crf: int | None = None,
    pixel_format: str = "yuv420p",
    threads: int = 0,
    quick: bool = True,
    verify_seconds: float = 2.0,
    timeout_seconds: float = 21_600.0,
    overwrite: bool = False,
) -> AutomaticBurnResult:
    """Find or build a subtitle with local tools, then hard-sub it."""
    started = perf_counter()
    source = media.resolve()
    target_language = normalize_language_tag(language)
    safe_language = target_language.replace("-", ".")
    target = output or source.with_name(f"{source.stem}.{safe_language}.hardsub.mkv")
    target = prepare_output(target, inputs=(source,), overwrite=overwrite)

    inspection_started = perf_counter()
    report = probe_media(source)
    inspection_seconds = perf_counter() - inspection_started

    with tempfile.TemporaryDirectory(prefix="lingomux-auto-burn-") as work_directory_name:
        work_directory = Path(work_directory_name)
        subtitle_started = perf_counter()
        subtitle_path, selection, subtitle_fit = _select_subtitle_source(
            source,
            report,
            target_language=target_language,
            explicit_subtitle=subtitle,
            work_directory=work_directory,
            provider_factory=provider_factory,
            translation_provider_factory=translation_provider_factory,
            source_language=source_language,
            whisper_fallback=whisper_fallback,
            speech_engine=speech_engine,
            whisper_model=whisper_model,
            whisper_model_directory=whisper_model_directory,
            whisper_device=whisper_device,
            whisper_threads=whisper_threads,
            faster_compute_type=faster_compute_type,
            allow_model_download=allow_model_download,
            model_records=model_records,
            search_local=search_local,
            search_embedded=search_embedded,
            title=title,
            year=year,
            season=season,
            episode=episode,
            request_limits=request_limits,
            sync_audio=sync_audio,
            audio_stream_index=audio_stream_index,
            audio_search_us=audio_search_us,
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
        )
        saved_subtitle: Path | None = None
        if selection.source in {"provider", "translated", "transcribed"} and save_provider_subtitle:
            saved_subtitle = _save_provider_subtitle(
                source,
                subtitle_path,
                language=target_language,
            )
            subtitle_path = saved_subtitle
        subtitle_seconds = perf_counter() - subtitle_started

        encoder_started = perf_counter()
        selected_encoder = (
            select_automatic_video_encoder() if video_encoder == "auto" else video_encoder
        )
        encoder_probe_seconds = perf_counter() - encoder_started

        encoding_started = perf_counter()
        burn = burn_subtitle(
            source,
            subtitle_path,
            output=target,
            language=target_language,
            media_report=report,
            video_stream_index=video_stream_index,
            style=style,
            fonts_directory=fonts_directory,
            video_encoder=selected_encoder,
            audio_encoder=audio_encoder,
            audio_bit_rate=audio_bit_rate,
            preset=preset,
            crf=crf,
            pixel_format=pixel_format,
            threads=threads,
            quick=quick,
            verify_seconds=verify_seconds,
            timeout_seconds=timeout_seconds,
            overwrite=overwrite,
        )
        encoding_seconds = perf_counter() - encoding_started

    return AutomaticBurnResult(
        output=burn.output,
        language=target_language,
        selection=selection,
        subtitle_fit=subtitle_fit,
        saved_subtitle=str(saved_subtitle) if saved_subtitle is not None else None,
        burn=burn,
        timings=AutomaticBurnTimings(
            inspection_seconds=inspection_seconds,
            subtitle_seconds=subtitle_seconds,
            encoder_probe_seconds=encoder_probe_seconds,
            encoding_seconds=encoding_seconds,
            total_seconds=perf_counter() - started,
        ),
    )


def _select_subtitle_source(
    media: Path,
    report: MediaReport,
    *,
    target_language: str,
    explicit_subtitle: Path | None,
    work_directory: Path,
    provider_factory: SubtitleProviderFactory | None,
    translation_provider_factory: TranslationProviderFactory | None,
    source_language: str | None,
    whisper_fallback: bool,
    speech_engine: Literal["auto", "whisper", "faster-whisper"],
    whisper_model: str,
    whisper_model_directory: Path | None,
    whisper_device: str | None,
    whisper_threads: int,
    faster_compute_type: str,
    allow_model_download: bool,
    model_records: Sequence[ModelRecord],
    search_local: bool,
    search_embedded: bool,
    title: str | None,
    year: int | None,
    season: int | None,
    episode: int | None,
    request_limits: AcquisitionRequestLimits | None,
    sync_audio: bool,
    audio_stream_index: int | None,
    audio_search_us: int,
    minimum_sync_score: float,
    minimum_sync_margin: float,
) -> tuple[Path, AutomaticSubtitleSelection, SubtitleMediaFit]:
    if explicit_subtitle is not None:
        selected = explicit_subtitle.resolve()
        if not selected.is_file():
            raise InvalidInputError(f"Subtitle file does not exist: {selected}")
        fit = assess_subtitle_fit(
            selected,
            language=target_language,
            media_duration_seconds=report.duration_seconds,
        )
        return (
            selected,
            AutomaticSubtitleSelection(source="explicit", detail=str(selected)),
            fit,
        )

    rejected_sources: list[str] = []
    if search_local:
        for local in _rank_local_subtitles(media, language=target_language):
            try:
                fit = assess_subtitle_fit(
                    local,
                    language=target_language,
                    media_duration_seconds=report.duration_seconds,
                )
            except InvalidInputError as error:
                rejected_sources.append(f"{local.name}: {error}")
                continue
            return (
                local,
                AutomaticSubtitleSelection(source="local", detail=str(local)),
                fit,
            )

    if search_embedded:
        stream = select_embedded_subtitle(report, language=target_language)
        if stream is not None:
            extracted = extract_subtitle(
                media,
                stream_index=stream.index,
                output=work_directory / f"embedded.{target_language}.srt",
                media_report=report,
            )
            try:
                fit = assess_subtitle_fit(
                    extracted,
                    language=target_language,
                    media_duration_seconds=report.duration_seconds,
                )
            except InvalidInputError as error:
                rejected_sources.append(f"embedded stream {stream.index}: {error}")
            else:
                return (
                    extracted,
                    AutomaticSubtitleSelection(
                        source="embedded",
                        detail=f"stream {stream.index} ({stream.codec}, {stream.language})",
                        stream_index=stream.index,
                    ),
                    fit,
                )

    if provider_factory is not None:
        try:
            provider = provider_factory()
            acquired = acquire_media_subtitle(
                provider,
                media,
                language=target_language,
                output_directory=work_directory,
                title=title,
                year=year,
                season=season,
                episode=episode,
                limits=request_limits,
                allow_tied_best=True,
                sync_audio=sync_audio,
                audio_stream_index=audio_stream_index,
                audio_search_us=audio_search_us,
                minimum_sync_score=minimum_sync_score,
                minimum_sync_margin=minimum_sync_margin,
            )
            acquired_path = Path(acquired.output)
            fit = assess_subtitle_fit(
                acquired_path,
                language=target_language,
                media_duration_seconds=report.duration_seconds,
            )
        except LingoMuxError as error:
            rejected_sources.append(f"provider: {error}")
        else:
            return (
                acquired_path,
                AutomaticSubtitleSelection(
                    source="provider",
                    detail=f"{acquired.provider_name} candidate {acquired.candidate_id}",
                    provider_id=acquired.provider_id,
                    candidate_id=acquired.candidate_id,
                    media_hash_match=acquired.media_hash_match,
                    synchronized=acquired.synchronized,
                ),
                fit,
            )

    try:
        translated = _translate_available_subtitle(
            media,
            report,
            target_language=target_language,
            source_language=source_language,
            provider_factory=translation_provider_factory,
            work_directory=work_directory,
            model_records=model_records,
        )
    except TranslationPairUnavailableError:
        if source_language is not None or not whisper_fallback:
            raise
        translated = None
    if translated is not None:
        return translated

    if whisper_fallback:
        return _transcribe_fallback(
            media,
            report,
            target_language=target_language,
            source_language=source_language,
            provider_factory=translation_provider_factory,
            work_directory=work_directory,
            audio_stream_index=audio_stream_index,
            speech_engine=speech_engine,
            model=whisper_model,
            model_directory=whisper_model_directory,
            device=whisper_device,
            threads=whisper_threads,
            faster_compute_type=faster_compute_type,
            allow_model_download=allow_model_download,
            model_records=model_records,
        )

    rejection = f"; rejected {rejected_sources[0]}" if rejected_sources else ""
    raise InvalidInputError(
        f"No usable target subtitle was found and no translatable source is available{rejection}"
    )


def _sidecar_score(path: Path, *, media_stem: str, target_language: str) -> int | None:
    words = _file_name_words(path.stem)
    if set(words) & REJECTED_SIDECAR_WORDS:
        return None
    aliases = LANGUAGE_NAME_ALIASES.get(target_language.split("-", maxsplit=1)[0], frozenset())
    language_score = 0
    language_position: int | None = None
    for position, word in enumerate(words):
        word_score = 0
        if word in aliases:
            word_score = 80
        try:
            normalized = normalize_language_tag(word)
        except InvalidInputError:
            normalized = None
        if normalized is not None:
            if normalized == target_language:
                word_score = max(word_score, 100)
            elif languages_match(normalized, target_language):
                word_score = max(word_score, 90)
        if word_score > language_score:
            language_score = word_score
            language_position = position
    if language_score == 0:
        return None
    assert language_position is not None
    identity_score = _sidecar_identity_score(
        words[:language_position],
        _file_name_words(media_stem),
    )
    if identity_score is None:
        return None
    suffix_score = {".srt": 20, ".vtt": 15, ".ass": 10, ".ssa": 5}[path.suffix.casefold()]
    checked_score = 10 if set(words) & CHECKED_SIDECAR_WORDS else 0
    sdh_score = -15 if set(words) & {"cc", "hi", "hoh", "sdh"} else 0
    return identity_score + language_score + suffix_score + checked_score + sdh_score


def _translate_available_subtitle(
    media: Path,
    report: MediaReport,
    *,
    target_language: str,
    source_language: str | None,
    provider_factory: TranslationProviderFactory | None,
    work_directory: Path,
    model_records: Sequence[ModelRecord],
) -> tuple[Path, AutomaticSubtitleSelection, SubtitleMediaFit] | None:
    if provider_factory is None:
        return None
    sources = _iter_translation_sources(
        media,
        report,
        target_language=target_language,
        source_language=source_language,
        work_directory=work_directory,
    )
    unavailable: dict[str, TranslationPairUnavailableError] = {}
    for subtitle_path, selected_language, source_detail in sources:
        if selected_language in unavailable:
            continue
        try:
            return _translate_selected_subtitle(
                subtitle_path,
                report,
                source_language=selected_language,
                target_language=target_language,
                source_detail=source_detail,
                provider_factory=provider_factory,
                work_directory=work_directory,
                model_records=model_records,
            )
        except TranslationPairUnavailableError as error:
            if source_language is not None:
                raise
            unavailable[selected_language] = error
    if len(unavailable) == 1:
        raise next(iter(unavailable.values()))
    if unavailable:
        languages = ", ".join(unavailable)
        raise TranslationPairUnavailableError(
            f"No installed translation path to {target_language} from: {languages}"
        )
    return None


def _translate_selected_subtitle(
    subtitle_path: Path,
    report: MediaReport,
    *,
    source_language: str,
    target_language: str,
    source_detail: str,
    provider_factory: TranslationProviderFactory,
    work_directory: Path,
    model_records: Sequence[ModelRecord],
    transcription_engine: str | None = None,
    transcription_model: str | None = None,
) -> tuple[Path, AutomaticSubtitleSelection, SubtitleMediaFit]:
    document = read_subtitle(subtitle_path, language=source_language)
    provider = provider_factory()
    require_selected_model(
        model_records,
        role="translation",
        name=_translation_model_name(provider),
    )
    translated = translate_document(
        document,
        provider,
        TranslationSettings(
            source_language=source_language,
            target_language=target_language,
        ),
    )
    integrity = check_translation_integrity(document, translated)
    if integrity.error_count:
        raise InvalidInputError(
            f"Offline translation integrity failed: {integrity.error_summary()}"
        )
    translated_path = write_srt(
        translated,
        work_directory / f"translated.{target_language}.srt",
    )
    fit = assess_subtitle_fit(
        translated_path,
        language=target_language,
        media_duration_seconds=report.duration_seconds,
    )
    return (
        translated_path,
        AutomaticSubtitleSelection(
            source="translated",
            detail=f"{source_detail} through {provider.name}",
            translated_from=source_language,
            translation_provider=provider.name,
            transcription_engine=transcription_engine,
            transcription_model=transcription_model,
        ),
        fit,
    )


def _transcribe_fallback(
    media: Path,
    report: MediaReport,
    *,
    target_language: str,
    source_language: str | None,
    provider_factory: TranslationProviderFactory | None,
    work_directory: Path,
    audio_stream_index: int | None,
    speech_engine: Literal["auto", "whisper", "faster-whisper"],
    model: str,
    model_directory: Path | None,
    device: str | None,
    threads: int,
    faster_compute_type: str,
    allow_model_download: bool,
    model_records: Sequence[ModelRecord],
) -> tuple[Path, AutomaticSubtitleSelection, SubtitleMediaFit]:
    selected_engine, python_executable = _select_speech_engine(speech_engine)
    selected_model = select_cached_speech_model(
        selected_engine,
        model,
        source_language=source_language,
        model_directory=model_directory,
        allow_model_download=allow_model_download,
    )
    speech_record = require_selected_model(
        model_records,
        role="speech-recognition",
        name=selected_model,
    )
    if selected_engine == "faster-whisper":
        transcription = transcribe_media_with_faster_whisper(
            media,
            output=work_directory / "speech.srt",
            media_report=report,
            language=source_language,
            audio_stream_index=audio_stream_index,
            model=selected_model,
            model_revision=speech_record.revision,
            model_record=speech_record,
            model_directory=model_directory,
            python_executable=python_executable,
            device=device or "auto",
            compute_type=faster_compute_type,
            threads=threads,
            allow_model_download=allow_model_download,
        )
    else:
        transcription = transcribe_media_with_whisper(
            media,
            output=work_directory / "speech.srt",
            media_report=report,
            language=source_language,
            audio_stream_index=audio_stream_index,
            model=selected_model,
            model_directory=model_directory,
            device=device,
            threads=threads,
            allow_model_download=allow_model_download,
        )
    speech_path = Path(transcription.output)
    if languages_match(transcription.language, target_language):
        fit = assess_subtitle_fit(
            speech_path,
            language=target_language,
            media_duration_seconds=report.duration_seconds,
        )
        return (
            speech_path,
            AutomaticSubtitleSelection(
                source="transcribed",
                detail=f"{selected_engine} {transcription.model}",
                transcription_engine=selected_engine,
                transcription_model=transcription.model,
            ),
            fit,
        )
    if provider_factory is None:
        raise InvalidInputError(
            f"Whisper transcribed {transcription.language}, but no offline translator is configured"
        )
    return _translate_selected_subtitle(
        speech_path,
        report,
        source_language=transcription.language,
        target_language=target_language,
        source_detail=f"{selected_engine} {transcription.model}",
        provider_factory=provider_factory,
        work_directory=work_directory,
        model_records=model_records,
        transcription_engine=selected_engine,
        transcription_model=transcription.model,
    )


def _translation_model_name(provider: TranslationProvider) -> str:
    configured = getattr(provider, "model", None)
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    return provider.name


def _select_speech_engine(
    requested: Literal["auto", "whisper", "faster-whisper"],
) -> tuple[Literal["whisper", "faster-whisper"], Path | None]:
    if requested != "auto":
        return requested, None
    runtime = discover_python_module(module="faster_whisper", distribution="faster-whisper")
    if runtime is not None:
        return "faster-whisper", runtime.executable
    return "whisper", None


def select_cached_speech_model(
    engine: Literal["whisper", "faster-whisper"],
    requested: str,
    *,
    source_language: str | None,
    model_directory: Path | None,
    allow_model_download: bool,
) -> str:
    normalized = requested.strip()
    if not normalized:
        raise InvalidInputError("Speech model cannot be empty")
    if normalized.casefold() != "auto":
        return normalized
    if engine == "faster-whisper":
        return _automatic_faster_model(
            source_language=source_language,
            model_directory=model_directory,
            allow_model_download=allow_model_download,
        )
    cache = (model_directory or _default_openai_model_cache()).resolve()
    for model in OPENAI_AUTO_MODELS:
        if (cache / f"{model}.pt").is_file():
            return model
    if allow_model_download:
        return "turbo"
    raise InvalidInputError(
        f"No cached OpenAI Whisper model was found in {cache}; "
        "choose --whisper-model or pass --allow-model-download"
    )


def _automatic_faster_model(
    *,
    source_language: str | None,
    model_directory: Path | None,
    allow_model_download: bool,
) -> str:
    if model_directory is not None and _is_ctranslate_model(model_directory):
        return str(model_directory.resolve())
    cache = (model_directory or _default_hugging_face_cache()).resolve()
    candidates = list(FASTER_AUTO_MODELS)
    if source_language is not None and languages_match(source_language, "en"):
        english_models = tuple(
            (name, f"Systran/faster-whisper-{name}")
            for name in ("medium.en", "small.en", "base.en", "tiny.en")
        )
        candidates[2:2] = english_models
    for model, repository in candidates:
        if _cached_hugging_face_model(cache, repository):
            return model
    if allow_model_download:
        return "large-v3-turbo"
    raise InvalidInputError(
        f"No cached faster-whisper model was found in {cache}; "
        "choose --whisper-model or pass --allow-model-download"
    )


def _default_hugging_face_cache() -> Path:
    explicit = os.environ.get("HUGGINGFACE_HUB_CACHE")
    if explicit:
        return Path(explicit)
    hugging_face_home = os.environ.get("HF_HOME")
    if hugging_face_home:
        return Path(hugging_face_home) / "hub"
    cache_home = os.environ.get("XDG_CACHE_HOME")
    root = Path(cache_home) if cache_home else Path.home() / ".cache"
    return root / "huggingface" / "hub"


def _default_openai_model_cache() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    root = Path(cache_home) if cache_home else Path.home() / ".cache"
    return root / "whisper"


def _cached_hugging_face_model(cache: Path, repository: str) -> bool:
    repository_directory = cache / f"models--{repository.replace('/', '--')}" / "snapshots"
    if not repository_directory.is_dir():
        return False
    try:
        snapshots = repository_directory.iterdir()
        return any(_is_ctranslate_model(snapshot) for snapshot in snapshots)
    except OSError:
        return False


def _is_ctranslate_model(path: Path) -> bool:
    return path.is_dir() and (path / "config.json").is_file() and (path / "model.bin").is_file()


def _iter_translation_sources(
    media: Path,
    report: MediaReport,
    *,
    target_language: str,
    source_language: str | None,
    work_directory: Path,
) -> Iterator[tuple[Path, str, str]]:
    if source_language is not None:
        normalized_source = normalize_language_tag(source_language)
        if languages_match(normalized_source, target_language):
            raise InvalidInputError("Translation source and target languages must differ")
        for local in _rank_local_subtitles(media, language=normalized_source):
            try:
                assess_subtitle_fit(
                    local,
                    language=normalized_source,
                    media_duration_seconds=report.duration_seconds,
                )
            except InvalidInputError:
                continue
            yield local, normalized_source, str(local)
            return
        embedded = select_embedded_subtitle(report, language=normalized_source)
        if embedded is None:
            return
        extracted = extract_subtitle(
            media,
            stream_index=embedded.index,
            output=work_directory / f"source.{normalized_source}.srt",
            media_report=report,
        )
        assess_subtitle_fit(
            extracted,
            language=normalized_source,
            media_duration_seconds=report.duration_seconds,
        )
        yield extracted, normalized_source, f"embedded stream {embedded.index}"
        return

    candidates = [
        stream
        for stream in report.streams_of_type("subtitle")
        if stream.codec in TEXT_SUBTITLE_CODECS
        and stream.language != "und"
        and not languages_match(stream.language, target_language)
        and infer_subtitle_subtype(stream)
        in {SubtitleSubtype.FULL_DIALOGUE, SubtitleSubtype.SDH, SubtitleSubtype.UNKNOWN}
    ]
    for stream in sorted(candidates, key=lambda item: (-_embedded_score(item), item.index)):
        selected_language = normalize_language_tag(stream.language)
        extracted = extract_subtitle(
            media,
            stream_index=stream.index,
            output=work_directory / f"source.{stream.index}.{selected_language}.srt",
            media_report=report,
        )
        try:
            assess_subtitle_fit(
                extracted,
                language=selected_language,
                media_duration_seconds=report.duration_seconds,
            )
        except InvalidInputError:
            continue
        yield extracted, selected_language, f"embedded stream {stream.index}"


def _file_name_words(value: str) -> tuple[str, ...]:
    return tuple(word for word in re.split(r"[_\W]+", value.casefold()) if word)


def _sidecar_identity_score(
    subtitle_words: tuple[str, ...],
    media_words: tuple[str, ...],
) -> int | None:
    if subtitle_words == media_words:
        return 100
    if not subtitle_words or media_words[: len(subtitle_words)] != subtitle_words:
        return None
    identity_characters = sum(len(word) for word in subtitle_words)
    if len(subtitle_words) < 2 and identity_characters < 4:
        return None
    return 50 + min(len(subtitle_words), 20)


def _embedded_score(stream: StreamInfo) -> int:
    subtype_score = {
        SubtitleSubtype.FULL_DIALOGUE: 100,
        SubtitleSubtype.SDH: 50,
        SubtitleSubtype.UNKNOWN: 20,
    }.get(infer_subtitle_subtype(stream), 0)
    codec_score = {
        "subrip": 20,
        "text": 20,
        "webvtt": 15,
        "ass": 10,
        "ssa": 10,
        "mov_text": 5,
        "eia_608": 1,
    }.get(stream.codec, 0)
    return subtype_score + codec_score + (10 if stream.is_default else 0)


def _save_provider_subtitle(media: Path, subtitle: Path, *, language: str) -> Path:
    source = subtitle.resolve()
    digest = _sha256(source)
    safe_language = language.replace("-", ".")
    target = media.with_name(
        f"{media.stem}.{safe_language}.lingomux.{digest[:12]}{source.suffix.casefold()}"
    ).resolve()
    if target.is_file():
        if _sha256(target) != digest:
            raise InvalidInputError(f"Cached subtitle content does not match its name: {target}")
        return target

    target = prepare_output(target, inputs=(media, source))
    staged = temporary_sibling(target)
    try:
        shutil.copyfile(source, staged)
        promote_outputs(((staged, target),))
    except OSError as error:
        raise InvalidInputError(f"Cannot save provider subtitle: {target}") from error
    finally:
        staged.unlink(missing_ok=True)
    return target


def _sha256(path: Path) -> str:
    try:
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()
    except OSError as error:
        raise InvalidInputError(f"Cannot read subtitle: {path}") from error
