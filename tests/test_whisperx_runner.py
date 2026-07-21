from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import CommandResult
from lingomux.transcription.discovery import PythonModuleRuntime
from lingomux.transcription.whisperx_runner import transcribe_media_with_whisperx


def test_transcribe_media_runs_whisperx_module(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")
    output = tmp_path / "movie.en.srt"
    calls: list[tuple[str, ...]] = []

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[StreamInfo(index=1, kind="audio", codec="aac", language="eng")],
        )

    def fake_discovery(
        *,
        module: str,
        distribution: str,
        executable: Path | None = None,
    ) -> PythonModuleRuntime:
        assert module == "whisperx"
        assert distribution == "whisperx"
        return PythonModuleRuntime(
            executable=python,
            python_version="3.12.10",
            package="whisperx",
            package_version="3.8.5",
        )

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(item) for item in arguments)
        calls.append(rendered)
        if rendered[:3] == (str(python), "-m", "whisperx"):
            output_directory = Path(rendered[rendered.index("--output_dir") + 1])
            (output_directory / "audio.json").write_text(
                '{"language":"en","segments":[{"start":0,"end":1,"text":"Hello",'
                '"words":[{"word":"Hello","start":0,"end":1,"score":0.9}]}]}',
                encoding="utf-8",
            )
        return CommandResult(args=rendered, stdout="", stderr="")

    monkeypatch.setattr("lingomux.transcription.whisperx_runner.probe_media", fake_probe)
    monkeypatch.setattr(
        "lingomux.transcription.whisperx_runner.discover_python_module",
        fake_discovery,
    )
    monkeypatch.setattr("lingomux.transcription.whisperx_runner.run_command", fake_run)

    report = transcribe_media_with_whisperx(
        media,
        output=output,
        language="en",
        model="large-v3",
        alignment_model="WAV2VEC2_ASR_BASE_960H",
        python_executable=python,
    )

    assert output.read_text(encoding="utf-8").endswith("Hello\n")
    assert report.package_version == "3.8.5"
    assert report.word_count == 1
    command = calls[1]
    assert command[:3] == (str(python), "-m", "whisperx")
    assert command[command.index("--model_cache_only") + 1] == "True"


def test_transcription_package_exports_whisperx() -> None:
    from lingomux import transcription

    assert transcription.transcribe_media_with_whisperx is transcribe_media_with_whisperx
    assert "WhisperXTranscriptionReport" in transcription.__all__
    assert "WhisperXResult" in transcription.__all__
