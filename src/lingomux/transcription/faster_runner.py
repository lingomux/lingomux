from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import InvalidInputError, TranscriptionError
from lingomux.languages import normalize_language_tag
from lingomux.media import probe_media
from lingomux.media.models import MediaReport
from lingomux.model_records import ModelRecord, verify_model_directory
from lingomux.paths import prepare_output, promote_outputs
from lingomux.process import run_command
from lingomux.subtitles import lint_document, read_srt, write_srt
from lingomux.transcription.audio import build_audio_extraction_plan, select_audio_track
from lingomux.transcription.confidence import (
    AsrConfidencePolicy,
    AsrConfidenceReport,
    evaluate_asr_confidence,
)
from lingomux.transcription.discovery import PythonModuleRuntime, discover_python_module
from lingomux.transcription.faster_whisper import (
    FasterWhisperResult,
    read_faster_whisper_json,
)
from lingomux.transcription.language_detection import (
    SpeechLanguageDecision,
    SpeechLanguagePolicy,
    decide_speech_language,
)
from lingomux.transcription.runner import (
    DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    validate_initial_prompt,
)


class FasterWhisperTranscriptionReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    output: str
    language: str
    language_probability: float | None
    audio_stream_index: int
    audio_track_language: str
    model: str
    model_revision: str | None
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
    result: FasterWhisperResult
    confidence_report: AsrConfidenceReport | None = None
    language_decision: SpeechLanguageDecision | None = None


def transcribe_media_with_faster_whisper(
    media: Path,
    *,
    output: Path,
    media_report: MediaReport | None = None,
    language: str | None = None,
    audio_stream_index: int | None = None,
    model: str = "large-v3",
    model_revision: str | None = None,
    model_record: ModelRecord | None = None,
    model_directory: Path | None = None,
    python_executable: Path | None = None,
    device: str = "auto",
    compute_type: str = "default",
    threads: int = 0,
    beam_size: int = 5,
    initial_prompt: str | None = None,
    vad_filter: bool = True,
    condition_on_previous_text: bool = True,
    confidence_policy: AsrConfidencePolicy | None = None,
    language_policy: SpeechLanguagePolicy | None = None,
    allow_model_download: bool = False,
    timeout_seconds: float = DEFAULT_TRANSCRIPTION_TIMEOUT_SECONDS,
    overwrite: bool = False,
) -> FasterWhisperTranscriptionReport:
    source = media.resolve()
    normalized_language = normalize_language_tag(language) if language else None
    normalized_model = _required_option(model, label="faster-whisper model")
    normalized_revision = _optional_option(model_revision, label="model revision")
    model_argument = normalized_model
    local_model = Path(normalized_model)
    uses_local_model = local_model.is_dir()
    if model_record is not None:
        if model_record.role != "speech-recognition" or model_record.name != normalized_model:
            raise InvalidInputError("faster-whisper model record must match the selected model")
        if normalized_revision not in {None, model_record.revision}:
            raise InvalidInputError("faster-whisper revision must match the model record")
        normalized_revision = model_record.revision
    if uses_local_model and normalized_revision is not None:
        if model_record is None:
            raise InvalidInputError("A pinned local faster-whisper model requires a model record")
        verified = verify_model_directory(
            local_model, sha256=model_record.sha256, label="faster-whisper speech model"
        )
        if not (verified / "tokenizer.json").is_file():
            raise InvalidInputError("A pinned faster-whisper model requires local tokenizer.json")
        model_argument = str(verified)
    normalized_device = _required_option(device, label="faster-whisper device")
    normalized_compute_type = _required_option(compute_type, label="compute type")
    normalized_prompt = validate_initial_prompt(initial_prompt)
    if threads < 0:
        raise InvalidInputError("faster-whisper thread count cannot be negative")
    if not 1 <= beam_size <= 20:
        raise InvalidInputError("faster-whisper beam size must be from 1 to 20")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise InvalidInputError("faster-whisper timeout must be a finite positive number")

    runtime = discover_python_module(
        module="faster_whisper",
        distribution="faster-whisper",
        executable=python_executable,
    )
    if runtime is None:
        raise InvalidInputError(
            "faster-whisper is not installed in a discoverable Python environment; "
            "pass --python-executable"
        )
    if normalized_revision is not None and not uses_local_model:
        version = re.match(r"^(\d+)\.(\d+)", runtime.package_version)
        if version is None or (int(version[1]), int(version[2])) < (1, 2):
            raise InvalidInputError(
                "Named model revisions require faster-whisper 1.2.0 or later; "
                f"found {runtime.package_version}. Upgrade it or pass --python-executable."
            )
    source_report = media_report or probe_media(source)
    if media_report is not None and Path(source_report.path).resolve() != source:
        raise InvalidInputError("Media report does not describe the faster-whisper source")
    selection = select_audio_track(
        source_report,
        language=normalized_language,
        stream_index=audio_stream_index,
    )
    target = prepare_output(output, inputs=(source,), overwrite=overwrite, suffix=".srt")

    with tempfile.TemporaryDirectory(prefix="lingomux-faster-whisper-") as temporary_directory:
        work = Path(temporary_directory)
        audio = work / "audio.wav"
        payload = work / "transcription.json"
        audio_plan = build_audio_extraction_plan(selection)
        run_command(audio_plan.ffmpeg_arguments(source, audio), timeout=600)
        command = _worker_command(
            runtime,
            audio=audio,
            output=payload,
            model=model_argument,
            model_revision=normalized_revision,
            model_directory=model_directory,
            language=normalized_language,
            device=normalized_device,
            compute_type=normalized_compute_type,
            threads=threads,
            beam_size=beam_size,
            initial_prompt=normalized_prompt,
            vad_filter=vad_filter,
            condition_on_previous_text=condition_on_previous_text,
            allow_model_download=allow_model_download,
        )
        run_command(command, timeout=timeout_seconds)
        result = read_faster_whisper_json(payload)
        language_decision = decide_speech_language(
            result.evidence,
            policy=language_policy,
        )
        staged_subtitle = write_srt(result.document, work / "transcription.srt")
        validated_document = read_srt(staged_subtitle, language=result.document.language)
        lint = lint_document(validated_document)
        if lint.error_count:
            raise TranscriptionError(
                f"faster-whisper subtitle has {lint.error_count} blocking timing or text errors"
            )
        confidence_report = evaluate_asr_confidence(
            result.evidence,
            policy=confidence_policy,
        )
        promote_outputs(((staged_subtitle, target),), overwrite=overwrite)

    evidence = result.evidence
    return FasterWhisperTranscriptionReport(
        output=str(target),
        language=validated_document.language,
        language_probability=evidence.language_probability,
        audio_stream_index=selection.stream_index,
        audio_track_language=selection.language,
        model=normalized_model,
        model_revision=normalized_revision,
        device=normalized_device,
        compute_type=normalized_compute_type,
        python_executable=str(runtime.executable),
        python_version=runtime.python_version,
        package_version=runtime.package_version,
        cue_count=len(validated_document.cues),
        word_count=len(evidence.words),
        timed_word_coverage=evidence.timed_word_coverage,
        duration_us=validated_document.duration_us,
        warning_count=lint.warning_count + confidence_report.issue_count,
        selection_reasons=selection.reasons,
        result=result,
        confidence_report=confidence_report,
        language_decision=language_decision,
    )


def _worker_command(
    runtime: PythonModuleRuntime,
    *,
    audio: Path,
    output: Path,
    model: str,
    model_revision: str | None,
    model_directory: Path | None,
    language: str | None,
    device: str,
    compute_type: str,
    threads: int,
    beam_size: int,
    initial_prompt: str | None,
    vad_filter: bool,
    condition_on_previous_text: bool,
    allow_model_download: bool,
) -> tuple[str | Path, ...]:
    worker = Path(__file__).with_name("_faster_worker.py")
    command: list[str | Path] = [
        runtime.executable,
        worker,
        audio,
        output,
        "--model",
        model,
        "--device",
        device,
        "--compute-type",
        compute_type,
        "--threads",
        str(threads),
        "--beam-size",
        str(beam_size),
    ]
    if model_revision is not None:
        command.extend(("--model-revision", model_revision))
    if model_directory is not None:
        command.extend(("--model-directory", model_directory.resolve()))
    if language is not None:
        command.extend(
            (
                "--language",
                language.split("-", maxsplit=1)[0],
                "--language-tag",
                language,
            )
        )
    if initial_prompt is not None:
        command.extend(("--initial-prompt", initial_prompt))
    if allow_model_download:
        command.append("--allow-model-download")
    if not vad_filter:
        command.append("--no-vad")
    if not condition_on_previous_text:
        command.append("--no-condition-on-previous-text")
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
