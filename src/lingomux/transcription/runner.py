from __future__ import annotations

import math
import os
import tempfile
import unicodedata
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, TranscriptionError
from lingomux.languages import normalize_language_tag
from lingomux.media import probe_media
from lingomux.media.models import MediaReport
from lingomux.paths import prepare_output, promote_outputs
from lingomux.process import find_executable, run_command
from lingomux.subtitles import lint_document, read_srt, write_srt
from lingomux.transcription.audio import build_audio_extraction_plan, select_audio_track
from lingomux.transcription.discovery import discover_python_module
from lingomux.transcription.whisper import read_whisper_json

DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS = 21_600.0
MAXIMUM_INITIAL_PROMPT_CHARACTERS = 2_000
WHISPER_MODULE_COMMAND = "from whisper.transcribe import cli; cli()"


class WhisperTranscriptionReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    output: str
    language: str
    audio_stream_index: int
    audio_track_language: str
    model: str
    device: str
    cue_count: int
    duration_us: int
    warning_count: int
    selection_reasons: tuple[str, ...]


def transcribe_media_with_whisper(
    media: Path,
    *,
    output: Path,
    media_report: MediaReport | None = None,
    language: str | None = None,
    audio_stream_index: int | None = None,
    model: str = "turbo",
    model_directory: Path | None = None,
    device: str | None = None,
    threads: int = 0,
    initial_prompt: str | None = None,
    allow_model_download: bool = False,
    timeout_seconds: float = DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    overwrite: bool = False,
) -> WhisperTranscriptionReport:
    source = media.resolve()
    normalized_language = normalize_language_tag(language) if language else None
    normalized_model = model.strip()
    if not normalized_model:
        raise InvalidInputError("Whisper model cannot be empty")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise InvalidInputError("Whisper timeout must be a finite positive number")
    if threads < 0:
        raise InvalidInputError("Whisper thread count cannot be negative")
    normalized_device = device.strip() if device else None
    if device is not None and not normalized_device:
        raise InvalidInputError("Whisper device cannot be empty")
    normalized_prompt = validate_initial_prompt(initial_prompt)

    report = media_report or probe_media(source)
    if media_report is not None and Path(report.path).resolve() != source:
        raise InvalidInputError("Media report does not describe the Whisper source")
    selection = select_audio_track(
        report,
        language=normalized_language,
        stream_index=audio_stream_index,
    )
    target = prepare_output(output, inputs=(source,), overwrite=overwrite, suffix=".srt")
    whisper = find_executable("whisper")
    whisper_command: tuple[str | Path, ...]
    if whisper is not None:
        whisper_command = (whisper,)
    else:
        runtime = discover_python_module(module="whisper", distribution="openai-whisper")
        whisper_command = (
            (runtime.executable, "-c", WHISPER_MODULE_COMMAND) if runtime is not None else ()
        )
    if not whisper_command:
        raise InvalidInputError(
            "Whisper is not available on PATH or in a discoverable Python environment; "
            "run lingomux doctor"
        )
    cache_directory = (model_directory or _default_model_directory()).resolve()
    if not allow_model_download and not (cache_directory / f"{normalized_model}.pt").is_file():
        raise InvalidInputError(
            f"Whisper model {normalized_model!r} is not cached in {cache_directory}; "
            "install it first or pass --allow-model-download"
        )

    with tempfile.TemporaryDirectory(prefix="lingomux-whisper-") as temporary_directory:
        work = Path(temporary_directory)
        audio = work / "audio.wav"
        audio_plan = build_audio_extraction_plan(selection)
        run_command(audio_plan.ffmpeg_arguments(source, audio), timeout=600)
        arguments: list[str | Path] = [
            *whisper_command,
            audio,
            "--model",
            normalized_model,
            "--model_dir",
            cache_directory,
            "--output_dir",
            work,
            "--output_format",
            "json",
            "--task",
            "transcribe",
            "--verbose",
            "False",
            "--word_timestamps",
            "True",
        ]
        if normalized_language is not None:
            arguments.extend(("--language", normalized_language.split("-", maxsplit=1)[0]))
        if normalized_device is not None:
            arguments.extend(("--device", normalized_device))
        if threads:
            arguments.extend(("--threads", str(threads)))
        if normalized_prompt is not None:
            arguments.extend(("--initial_prompt", normalized_prompt))
        run_command(arguments, timeout=timeout_seconds)
        document = read_whisper_json(
            work / "audio.json",
            language=normalized_language,
        )
        staged_subtitle = write_srt(document, work / "transcription.srt")
        validated_document = read_srt(staged_subtitle, language=document.language)
        lint = lint_document(validated_document)
        if lint.error_count:
            raise TranscriptionError(
                f"Whisper subtitle has {lint.error_count} blocking timing or text errors"
            )
        promote_outputs(((staged_subtitle, target),), overwrite=overwrite)
        result = target
        document = validated_document

    return WhisperTranscriptionReport(
        output=str(result),
        language=document.language,
        audio_stream_index=selection.stream_index,
        audio_track_language=selection.language,
        model=normalized_model,
        device=normalized_device or "auto",
        cue_count=len(document.cues),
        duration_us=document.duration_us,
        warning_count=lint.warning_count,
        selection_reasons=selection.reasons,
    )


def _default_model_directory() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    root = Path(cache_home) if cache_home else Path.home() / ".cache"
    return root / "whisper"


def validate_initial_prompt(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise InvalidInputError("Whisper initial prompt cannot be empty")
    if len(normalized) > MAXIMUM_INITIAL_PROMPT_CHARACTERS:
        raise InvalidInputError(
            f"Whisper initial prompt cannot exceed {MAXIMUM_INITIAL_PROMPT_CHARACTERS} characters"
        )
    if any(unicodedata.category(character) == "Cc" for character in normalized):
        raise InvalidInputError("Whisper initial prompt cannot contain control characters")
    return normalized
