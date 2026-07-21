from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError, TranscriptionError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.paths import promote_outputs
from lingomux.process import CommandResult
from lingomux.subtitles import TimedDocument
from lingomux.transcription import transcribe_media_with_whisper
from lingomux.transcription.discovery import PythonModuleRuntime
from lingomux.transcription.runner import validate_initial_prompt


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
    media, model_directory, calls = successful_whisper_environment(tmp_path, monkeypatch)
    output = tmp_path / "movie.en.srt"
    output.write_text("old subtitle", encoding="utf-8")

    result = transcribe_media_with_whisper(
        media,
        output=output,
        language="en-US",
        model="small",
        model_directory=model_directory,
        device="cpu",
        threads=4,
        initial_prompt="Captain Acme",
        overwrite=True,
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
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def test_transcribe_media_reuses_a_matching_media_report(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media, model_directory, _calls = successful_whisper_environment(tmp_path, monkeypatch)
    report = media_report(media)

    def reject_probe(_media: Path) -> MediaReport:
        raise AssertionError("media should not be probed")

    monkeypatch.setattr("lingomux.transcription.runner.probe_media", reject_probe)

    result = transcribe_media_with_whisper(
        media,
        output=tmp_path / "movie.en.srt",
        media_report=report,
        language="en",
        model="small",
        model_directory=model_directory,
    )

    assert result.cue_count == 1


def test_transcribe_media_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media, model_directory, _calls = successful_whisper_environment(tmp_path, monkeypatch)
    output = tmp_path / "movie.en.srt"

    def local_temporary_directory(*, prefix: str) -> TemporaryDirectory[str]:
        return TemporaryDirectory(prefix=prefix, dir=tmp_path)

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr(
        "lingomux.transcription.runner.tempfile.TemporaryDirectory",
        local_temporary_directory,
    )
    monkeypatch.setattr("lingomux.transcription.runner.promote_outputs", race_before_promotion)

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        transcribe_media_with_whisper(
            media,
            output=output,
            language="en",
            model="small",
            model_directory=model_directory,
        )

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob("lingomux-whisper-*"))


def test_transcribe_media_validates_the_staged_subtitle(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media, model_directory, _calls = successful_whisper_environment(tmp_path, monkeypatch)
    output = tmp_path / "movie.en.srt"

    def local_temporary_directory(*, prefix: str) -> TemporaryDirectory[str]:
        return TemporaryDirectory(prefix=prefix, dir=tmp_path)

    def empty_staged_subtitle(_path: Path, *, language: str) -> TimedDocument:
        return TimedDocument(language=language)

    monkeypatch.setattr(
        "lingomux.transcription.runner.tempfile.TemporaryDirectory",
        local_temporary_directory,
    )
    monkeypatch.setattr("lingomux.transcription.runner.read_srt", empty_staged_subtitle)

    with pytest.raises(TranscriptionError, match="blocking timing or text errors"):
        transcribe_media_with_whisper(
            media,
            output=output,
            language="en",
            model="small",
            model_directory=model_directory,
        )

    assert not output.exists()
    assert not list(tmp_path.glob("lingomux-whisper-*"))


def successful_whisper_environment(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> tuple[Path, Path, list[tuple[tuple[str, ...], float | None]]]:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    model_directory = tmp_path / "models"
    model_directory.mkdir()
    (model_directory / "small.pt").write_bytes(b"model")
    calls: list[tuple[tuple[str, ...], float | None]] = []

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

    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", found_whisper)
    monkeypatch.setattr("lingomux.transcription.runner.run_command", fake_run)
    return media, model_directory, calls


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

    def missing_runtime(**_options: object) -> None:
        return None

    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", missing_whisper)
    monkeypatch.setattr(
        "lingomux.transcription.runner.discover_python_module",
        missing_runtime,
    )

    with pytest.raises(InvalidInputError, match="not available"):
        transcribe_media_with_whisper(
            media,
            output=tmp_path / "movie.en.srt",
            language="en",
        )


def test_transcribe_media_discovers_a_python_whisper_install(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    model_directory = tmp_path / "models"
    model_directory.mkdir()
    (model_directory / "small.pt").write_bytes(b"model")
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")
    calls: list[tuple[str, ...]] = []

    def fake_run(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        rendered = tuple(str(item) for item in args)
        calls.append(rendered)
        if rendered[0] == str(python.resolve()):
            output_directory = Path(rendered[rendered.index("--output_dir") + 1])
            (output_directory / "audio.json").write_text(
                '{"language":"en","segments":['
                '{"start":0.0,"end":1.5,"text":"Discovered Whisper."}]}',
                encoding="utf-8",
            )
        return CommandResult(args=rendered, stdout="", stderr="")

    runtime = PythonModuleRuntime(
        executable=python.resolve(),
        python_version="3.12.0",
        package="openai-whisper",
        package_version="20250625",
    )

    def found_runtime(**_options: object) -> PythonModuleRuntime:
        return runtime

    monkeypatch.setattr("lingomux.transcription.runner.probe_media", media_report)
    monkeypatch.setattr("lingomux.transcription.runner.find_executable", missing_whisper)
    monkeypatch.setattr(
        "lingomux.transcription.runner.discover_python_module",
        found_runtime,
    )
    monkeypatch.setattr("lingomux.transcription.runner.run_command", fake_run)

    result = transcribe_media_with_whisper(
        media,
        output=tmp_path / "movie.en.srt",
        language="en",
        model="small",
        model_directory=model_directory,
    )

    whisper_command = calls[1]
    assert whisper_command[:2] == (str(python.resolve()), "-c")
    assert "from whisper.transcribe import cli" in whisper_command[2]
    assert result.cue_count == 1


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


def test_initial_prompt_validator_returns_trimmed_text() -> None:
    assert validate_initial_prompt("  Captain Acme  ") == "Captain Acme"
