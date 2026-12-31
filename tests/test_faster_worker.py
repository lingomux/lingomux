from argparse import Namespace
from pathlib import Path
from typing import cast

from lingomux.transcription._faster_worker import ModelFactory, external_import_paths, transcribe


class FakeWord:
    word = " Hello"
    start = 0.1
    end = 0.5
    probability = 0.91


class FakeSegment:
    start = 0.1
    end = 0.8
    text = " Hello"
    avg_logprob = -0.2
    no_speech_prob = 0.05
    words = (FakeWord(),)


class FakeInfo:
    language = "en"
    language_probability = 0.98
    duration = 1.0
    duration_after_vad = 0.7


class FakeModel:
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
    ) -> tuple[tuple[FakeSegment, ...], FakeInfo]:
        return (FakeSegment(),), FakeInfo()


def test_faster_worker_serializes_engine_result(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def factory(
        model: str,
        *,
        device: str,
        compute_type: str,
        download_root: str | None,
        local_files_only: bool,
        cpu_threads: int,
        revision: str | None = None,
    ) -> FakeModel:
        seen["model"] = model
        seen.update(
            device=device,
            compute_type=compute_type,
            download_root=download_root,
            local_files_only=local_files_only,
            cpu_threads=cpu_threads,
            revision=revision,
        )
        return FakeModel()

    payload = transcribe(
        Namespace(
            audio=tmp_path / "audio.wav",
            model="base.en",
            model_revision="revision-1",
            model_directory=tmp_path / "models",
            language="en",
            language_tag="en-US",
            device="cuda",
            compute_type="float16",
            threads=4,
            beam_size=5,
            initial_prompt=None,
            allow_model_download=False,
            no_vad=False,
            no_condition_on_previous_text=False,
        ),
        factory=cast(ModelFactory, factory),
    )

    assert seen["model"] == "base.en"
    assert seen["revision"] == "revision-1"
    assert seen["local_files_only"] is True
    assert payload["language"] == "en"
    assert payload["language_override"] == "en-US"
    assert payload["vad_filter"] is True
    assert payload["audio_duration"] == 1.0
    assert payload["vad_speech_duration"] == 0.7
    segments = payload["segments"]
    assert isinstance(segments, list)
    assert segments[0]["no_speech_probability"] == 0.05
    assert segments[0]["words"][0]["probability"] == 0.91


def test_worker_import_paths_exclude_internal_parser() -> None:
    worker_directory = Path(__file__).parents[1] / "src" / "lingomux" / "transcription"
    other_directory = worker_directory.parent

    paths = external_import_paths((str(worker_directory), str(other_directory), ""))

    assert str(worker_directory) not in paths
    assert str(other_directory) in paths
    assert "" not in paths
