from __future__ import annotations

import math
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, TranscriptionError
from lingomux.languages import normalize_language_tag
from lingomux.media import probe_media
from lingomux.model_records import ModelRecord, verify_model_directory
from lingomux.paths import prepare_output, promote_outputs
from lingomux.process import run_command
from lingomux.subtitles import lint_document, read_srt, write_srt
from lingomux.transcription.audio import build_audio_extraction_plan, select_audio_track
from lingomux.transcription.discovery import PythonModuleRuntime, discover_python_module
from lingomux.transcription.runner import (
    DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    validate_initial_prompt,
)
from lingomux.transcription.whisperx import WhisperXResult, read_whisperx_cli_json


class WhisperXTranscriptionReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    language: str
    language_probability: float | None
    audio_stream_index: int
    audio_track_language: str
    model: str
    model_revision: str | None
    alignment_model: str | None
    device: str
    compute_type: str
    python_executable: str
    python_version: str
    package_version: str
    cue_count: int
    word_count: int
    timed_word_coverage: float
    duration_us: int
    warning_count: int
    selection_reasons: tuple[str, ...]
    result: WhisperXResult


def transcribe_media_with_whisperx(
    media: Path,
    *,
    output: Path,
    language: str | None = None,
    audio_stream_index: int | None = None,
    model: str = "large-v3",
    model_revision: str | None = None,
    alignment_model: str | None = None,
    model_artifact: tuple[Path, ModelRecord] | None = None,
    alignment_artifact: tuple[Path, ModelRecord] | None = None,
    model_directory: Path | None = None,
    python_executable: Path | None = None,
    device: str = "cuda",
    compute_type: str = "float16",
    threads: int = 0,
    batch_size: int = 8,
    initial_prompt: str | None = None,
    hotwords: str | None = None,
    allow_model_download: bool = False,
    timeout_seconds: float = DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    overwrite: bool = False,
) -> WhisperXTranscriptionReport:
    source = media.resolve()
    normalized_language = normalize_language_tag(language) if language else None
    normalized_model = _required_option(model, label="WhisperX model")
    normalized_revision = _optional_option(model_revision, label="model revision")
    normalized_alignment = _optional_option(alignment_model, label="alignment model")
    normalized_device = _required_option(device, label="WhisperX device")
    normalized_compute_type = _required_option(compute_type, label="compute type")
    normalized_prompt = validate_initial_prompt(initial_prompt)
    normalized_hotwords = _optional_option(hotwords, label="hotwords")
    if threads < 0:
        raise InvalidInputError("WhisperX thread count cannot be negative")
    if not 1 <= batch_size <= 128:
        raise InvalidInputError("WhisperX batch size must be from 1 to 128")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise InvalidInputError("WhisperX timeout must be a finite positive number")

    speech_argument = normalized_model
    alignment_argument = normalized_alignment
    if model_artifact is not None or alignment_artifact is not None or normalized_revision:
        if model_artifact is None or alignment_artifact is None or normalized_language is None:
            raise InvalidInputError(
                "Pinned WhisperX runs require both local model directories and an explicit language"
            )
        speech_path, speech_record = model_artifact
        alignment_path, alignment_record = alignment_artifact
        if (
            speech_record.role != "speech-recognition"
            or speech_record.name != normalized_model
            or normalized_revision not in {None, speech_record.revision}
            or alignment_record.role != "alignment"
            or alignment_record.name != normalized_alignment
        ):
            raise InvalidInputError("WhisperX model records must match the selected models")
        speech_argument = str(
            verify_model_directory(
                speech_path, sha256=speech_record.sha256, label="WhisperX speech model"
            )
        )
        alignment_argument = str(
            verify_model_directory(
                alignment_path, sha256=alignment_record.sha256, label="WhisperX alignment model"
            )
        )
        if not (Path(speech_argument) / "tokenizer.json").is_file():
            raise InvalidInputError("A pinned WhisperX speech model requires local tokenizer.json")
        normalized_revision = speech_record.revision

    runtime = discover_python_module(
        module="whisperx",
        distribution="whisperx",
        executable=python_executable,
    )
    if runtime is None:
        raise InvalidInputError(
            "WhisperX is not installed in a discoverable Python environment; "
            "pass --python-executable"
        )
    media_report = probe_media(source)
    selection = select_audio_track(
        media_report,
        language=normalized_language,
        stream_index=audio_stream_index,
    )
    target = prepare_output(output, inputs=(source,), overwrite=overwrite, suffix=".srt")

    with tempfile.TemporaryDirectory(prefix="lingomux-whisperx-") as temporary_directory:
        work = Path(temporary_directory)
        audio = work / "audio.wav"
        audio_plan = build_audio_extraction_plan(selection)
        run_command(audio_plan.ffmpeg_arguments(source, audio), timeout=600)
        command = _whisperx_command(
            runtime,
            audio=audio,
            output_directory=work,
            model=speech_argument,
            alignment_model=alignment_argument,
            model_directory=model_directory,
            language=normalized_language,
            device=normalized_device,
            compute_type=normalized_compute_type,
            threads=threads,
            batch_size=batch_size,
            initial_prompt=normalized_prompt,
            hotwords=normalized_hotwords,
            allow_model_download=allow_model_download,
        )
        run_command(command, timeout=timeout_seconds)
        result = read_whisperx_cli_json(
            work / "audio.json",
            model=normalized_model,
            model_revision=normalized_revision,
            alignment_model=normalized_alignment,
            device=normalized_device,
            compute_type=normalized_compute_type,
            language=normalized_language,
        )
        staged_subtitle = write_srt(result.document, work / "transcription.srt")
        validated_document = read_srt(staged_subtitle, language=result.document.language)
        lint = lint_document(validated_document)
        if lint.error_count:
            raise TranscriptionError(
                f"WhisperX subtitle has {lint.error_count} blocking timing or text errors"
            )
        promote_outputs(((staged_subtitle, target),), overwrite=overwrite)

    evidence = result.evidence
    return WhisperXTranscriptionReport(
        output=str(target),
        language=validated_document.language,
        language_probability=evidence.language_probability,
        audio_stream_index=selection.stream_index,
        audio_track_language=selection.language,
        model=normalized_model,
        model_revision=normalized_revision,
        alignment_model=normalized_alignment,
        device=normalized_device,
        compute_type=normalized_compute_type,
        python_executable=str(runtime.executable),
        python_version=runtime.python_version,
        package_version=runtime.package_version,
        cue_count=len(validated_document.cues),
        word_count=len(evidence.words),
        timed_word_coverage=evidence.timed_word_coverage,
        duration_us=validated_document.duration_us,
        warning_count=lint.warning_count,
        selection_reasons=selection.reasons,
        result=result,
    )


def _whisperx_command(
    runtime: PythonModuleRuntime,
    *,
    audio: Path,
    output_directory: Path,
    model: str,
    alignment_model: str | None,
    model_directory: Path | None,
    language: str | None,
    device: str,
    compute_type: str,
    threads: int,
    batch_size: int,
    initial_prompt: str | None,
    hotwords: str | None,
    allow_model_download: bool,
) -> tuple[str | Path, ...]:
    command: list[str | Path] = [
        runtime.executable,
        "-m",
        "whisperx",
        audio,
        "--model",
        model,
        "--device",
        device,
        "--compute_type",
        compute_type,
        "--batch_size",
        str(batch_size),
        "--threads",
        str(threads),
        "--output_dir",
        output_directory,
        "--output_format",
        "json",
        "--verbose",
        "False",
        "--print_progress",
        "False",
        "--model_cache_only",
        str(not allow_model_download),
    ]
    if alignment_model is not None:
        command.extend(("--align_model", alignment_model))
    if model_directory is not None:
        command.extend(("--model_dir", model_directory.resolve()))
    if language is not None:
        command.extend(("--language", language.split("-", maxsplit=1)[0]))
    if initial_prompt is not None:
        command.extend(("--initial_prompt", initial_prompt))
    if hotwords is not None:
        command.extend(("--hotwords", hotwords))
    return tuple(command)


def _required_option(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise InvalidInputError(f"{label.capitalize()} cannot be empty")
    return normalized


def _optional_option(value: str | None, *, label: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise InvalidInputError(f"{label.capitalize()} cannot be empty")
    return normalized
