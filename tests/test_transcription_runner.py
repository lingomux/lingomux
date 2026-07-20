from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import CommandResult
from lingomux.transcription import transcribe_media_with_whisper


def media_report(media: Path) -> MediaReport:
    return MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[
            StreamInfo(index=0, kind="video", codec="h264"),
            StreamInfo(
                index=1,
                kind="audio",
                codec="aac",
                language="eng",
                disposition={"default": 1},
            ),
        ],
    )


def found_whisper(_name: str) -> Path:
    return Path("whisper")


def missing_whisper(_name: str) -> None:
    return None


def test_transcribe_media_runs_installed_whisper(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    model_directory = tmp_path / "models"
    model_directory.mkdir()
    (model_directory / "small.pt").write_bytes(b"model")
    calls: list[tuple[tuple[str, ...], float | None]] = []

    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", found_whisper)

    def fake_run(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(item) for item in args)
        calls.append((rendered, timeout))
        if rendered[0] == "whisper":
            output_directory = Path(rendered[rendered.index("--output_dir") + 1])
            (output_directory / "audio.json").write_text(
                '{"language":"en","segments":['
                '{"start":0.0,"end":1.5,"text":"Hello from Whisper."}]}',
                encoding="utf-8",
            )
        return CommandResult(args=rendered, stdout="", stderr="")

    monkeypatch.setattr("lingomux.transcription.runner.run_command", fake_run)

    result = transcribe_media_with_whisper(
        media,
        output=tmp_path / "movie.en.srt",
        language="en-US",
        model="small",
        model_directory=model_directory,
        device="cpu",
        threads=4,
        initial_prompt="Captain Acme",
    )

    assert result.language == "en-US"
    assert result.audio_stream_index == 1
    assert result.cue_count == 1
    assert Path(result.output).read_text(encoding="utf-8").endswith("Hello from Whisper.\n")
    assert calls[0][0][0] == "ffmpeg"
    whisper_arguments = calls[1][0]
    assert whisper_arguments[0] == "whisper"
    assert whisper_arguments[whisper_arguments.index("--language") + 1] == "en"
    assert whisper_arguments[whisper_arguments.index("--device") + 1] == "cpu"
    assert whisper_arguments[whisper_arguments.index("--threads") + 1] == "4"
    assert whisper_arguments[whisper_arguments.index("--initial_prompt") + 1] == "Captain Acme"


def test_transcribe_media_requires_a_cached_model(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    model_directory = tmp_path / "models"
    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", found_whisper)

    with pytest.raises(InvalidInputError, match="is not cached"):
        transcribe_media_with_whisper(
            media,
            output=tmp_path / "movie.en.srt",
            language="en",
            model="small",
            model_directory=model_directory,
        )


def test_transcribe_media_requires_the_whisper_cli(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", missing_whisper)

    with pytest.raises(InvalidInputError, match="not installed"):
        transcribe_media_with_whisper(
            media,
            output=tmp_path / "movie.en.srt",
            language="en",
        )


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("model", "model cannot be empty"),
        ("timeout", "timeout must be"),
        ("threads", "thread count"),
        ("device", "device cannot be empty"),
        ("prompt-empty", "prompt cannot be empty"),
        ("prompt-long", "prompt cannot exceed"),
        ("prompt-control", "prompt cannot contain control"),
    ],
)
def test_transcribe_media_validates_runtime_options(
    tmp_path: Path,
    case: str,
    message: str,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "movie.en.srt"

    with pytest.raises(InvalidInputError, match=message):
        if case == "model":
            transcribe_media_with_whisper(media, output=output, model=" ")
        elif case == "timeout":
            transcribe_media_with_whisper(media, output=output, timeout_seconds=float("nan"))
        elif case == "threads":
            transcribe_media_with_whisper(media, output=output, threads=-1)
        elif case == "device":
            transcribe_media_with_whisper(media, output=output, device=" ")
        elif case == "prompt-empty":
            transcribe_media_with_whisper(media, output=output, initial_prompt=" ")
        elif case == "prompt-long":
            transcribe_media_with_whisper(media, output=output, initial_prompt="x" * 2_001)
        else:
            transcribe_media_with_whisper(media, output=output, initial_prompt="bad\ncontrol")
