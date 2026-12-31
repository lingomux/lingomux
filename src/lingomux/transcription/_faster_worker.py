from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol, cast


class WordLike(Protocol):
    word: str
    start: float | None
    end: float | None
    probability: float | None


class SegmentLike(Protocol):
    start: float
    end: float
    text: str
    avg_logprob: float
    no_speech_prob: float
    words: Iterable[WordLike] | None


class InfoLike(Protocol):
    language: str
    language_probability: float
    duration: float
    duration_after_vad: float


class ModelLike(Protocol):
    def transcribe(
        self,
        audio: str,
        *,
        language: str | None,
        beam_size: int,
        vad_filter: bool,
        word_timestamps: bool,
        initial_prompt: str | None,
        condition_on_previous_text: bool,
    ) -> tuple[Iterable[SegmentLike], InfoLike]: ...


class ModelFactory(Protocol):
    def __call__(
        self,
        model: str,
        *,
        device: str,
        compute_type: str,
        download_root: str | None,
        local_files_only: bool,
        cpu_threads: int,
        revision: str | None = None,
    ) -> ModelLike: ...


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run faster-whisper for LingoMux")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-revision")
    parser.add_argument("--model-directory", type=Path)
    parser.add_argument("--language")
    parser.add_argument("--language-tag")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--compute-type", default="default")
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--initial-prompt")
    parser.add_argument("--allow-model-download", action="store_true")
    parser.add_argument("--no-vad", action="store_true")
    parser.add_argument("--no-condition-on-previous-text", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    factory = load_model_factory()
    payload = transcribe(arguments, factory=factory)
    arguments.output.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return 0


def load_model_factory() -> ModelFactory:
    original_paths = sys.path.copy()
    sys.path[:] = external_import_paths(original_paths)
    try:
        module = importlib.import_module("faster_whisper")
    finally:
        sys.path[:] = original_paths
    return cast(ModelFactory, module.WhisperModel)


def external_import_paths(paths: Sequence[str]) -> list[str]:
    worker_directory = Path(__file__).resolve().parent
    return [entry for entry in paths if entry and Path(entry).resolve() != worker_directory]


def transcribe(arguments: argparse.Namespace, *, factory: ModelFactory) -> dict[str, object]:
    model_directory = str(arguments.model_directory) if arguments.model_directory else None
    revision: str | None = arguments.model_revision
    revision_options = (
        {} if revision is None or Path(arguments.model).is_dir() else {"revision": revision}
    )
    model = factory(
        arguments.model,
        device=arguments.device,
        compute_type=arguments.compute_type,
        download_root=model_directory,
        local_files_only=not arguments.allow_model_download,
        cpu_threads=arguments.threads,
        **revision_options,
    )
    raw_segments, info = model.transcribe(
        str(arguments.audio),
        language=arguments.language,
        beam_size=arguments.beam_size,
        vad_filter=not arguments.no_vad,
        word_timestamps=True,
        initial_prompt=arguments.initial_prompt,
        condition_on_previous_text=not arguments.no_condition_on_previous_text,
    )
    segments = [_segment_payload(segment) for segment in raw_segments]
    return {
        "model": arguments.model,
        "model_revision": arguments.model_revision,
        "device": arguments.device,
        "compute_type": arguments.compute_type,
        "language": info.language,
        "language_probability": info.language_probability,
        "language_override": arguments.language_tag,
        "vad_filter": not arguments.no_vad,
        "audio_duration": info.duration,
        "vad_speech_duration": info.duration_after_vad,
        "segments": segments,
    }


def _segment_payload(segment: SegmentLike) -> dict[str, object]:
    return {
        "start": segment.start,
        "end": segment.end,
        "text": segment.text,
        "avg_logprob": segment.avg_logprob,
        "no_speech_probability": segment.no_speech_prob,
        "words": [
            {
                "word": word.word,
                "start": word.start,
                "end": word.end,
                "probability": word.probability,
            }
            for word in segment.words or ()
        ],
    }


if __name__ == "__main__":
    raise SystemExit(main())
