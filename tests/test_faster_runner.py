from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import CommandResult
from lingomux.transcription.discovery import PythonModuleRuntime
from lingomux.transcription.faster_runner import transcribe_media_with_faster_whisper


@pytest.mark.parametrize(
    ("package_version", "revision", "rejected"),
    [("1.1.0", None, False), ("1.1.0", "fixed-revision", True), ("1.2.0", "fixed-revision", False)],
)
def test_transcribe_media_runs_faster_whisper_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    package_version: str,
    revision: str | None,
    rejected: bool,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")
    output = tmp_path / "movie.en.srt"
    calls: list[tuple[str, ...]] = []

    def fake_probe_media(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[
                StreamInfo(
                    index=1,
                    kind="audio",
                    codec="aac",
                    language="eng",
                    disposition={"default": 1},
                )
            ],
        )

    monkeypatch.setattr("lingomux.transcription.faster_runner.probe_media", fake_probe_media)

    def fake_discovery(
        *,
        module: str,
        distribution: str,
        executable: Path | None = None,
    ) -> PythonModuleRuntime:
        assert module == "faster_whisper"
        assert distribution == "faster-whisper"
        assert executable == python
        return PythonModuleRuntime(
            executable=python,
            python_version="3.12.10",
            package="faster-whisper",
            package_version=package_version,
        )

    monkeypatch.setattr(
        "lingomux.transcription.faster_runner.discover_python_module",
        fake_discovery,
    )

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(item) for item in arguments)
        calls.append(rendered)
        if rendered[0] == str(python):
            payload = Path(rendered[3])
            payload.write_text(
                '{"model":"base.en","device":"cuda","compute_type":"float16",'
                '"language":"en","language_probability":0.99,'
                '"language_override":"en-US","segments":['
                '{"start":0.0,"end":1.0,"text":"Hello world","words":['
                '{"word":"Hello","start":0.0,"end":0.4,"probability":0.9},'
                '{"word":"world","start":0.5,"end":1.0,"probability":0.8}]}]}',
                encoding="utf-8",
            )
        return CommandResult(args=rendered, stdout="", stderr="")

    monkeypatch.setattr("lingomux.transcription.faster_runner.run_command", fake_run)

    if rejected:
        with pytest.raises(InvalidInputError, match="require faster-whisper 1.2.0 or later"):
            transcribe_media_with_faster_whisper(
                media,
                output=output,
                model_revision=revision,
                python_executable=python,
            )
        assert calls == []
        assert not output.exists()
        return

    report = transcribe_media_with_faster_whisper(
        media,
        output=output,
        language="en-US",
        model="base.en",
        model_revision=revision,
        python_executable=python,
        device="cuda",
        compute_type="float16",
    )

    assert output.read_text(encoding="utf-8").endswith("Hello world\n")
    assert report.language == "en"
    assert report.language_probability == 0.99
    assert report.word_count == 2
    assert report.timed_word_coverage == 1.0
    assert report.confidence_report is not None
    assert report.confidence_report.issue_count == 0
    assert report.language_decision is not None
    assert report.language_decision.source == "override"
    assert report.language_decision.override == "en-US"
    assert calls[0][0] == "ffmpeg"
    assert calls[1][0] == str(python)
    assert "--language" in calls[1]
    assert calls[1][calls[1].index("--language-tag") + 1] == "en-US"
    if revision is not None:
        assert calls[1][calls[1].index("--model-revision") + 1] == revision
    else:
        assert "--model-revision" not in calls[1]


def test_faster_whisper_reuses_a_matching_media_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")
    report = MediaReport(
        path=str(media.resolve()),
        format_name="matroska",
        streams=[StreamInfo(index=1, kind="audio", codec="aac", language="en")],
    )

    def reject_probe(_path: Path) -> MediaReport:
        raise AssertionError("media should not be probed")

    def fake_discovery(**_options: object) -> PythonModuleRuntime:
        return PythonModuleRuntime(
            executable=python,
            python_version="3.12.10",
            package="faster-whisper",
            package_version="1.2.1",
        )

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        rendered = tuple(str(item) for item in arguments)
        if rendered[0] == str(python):
            Path(rendered[3]).write_text(
                '{"model":"small","device":"cpu","compute_type":"int8",'
                '"language":"en","language_override":"en","segments":['
                '{"start":0.0,"end":1.0,"text":"Hello","words":[]}]}',
                encoding="utf-8",
            )
        return CommandResult(args=rendered, stdout="", stderr="")

    monkeypatch.setattr("lingomux.transcription.faster_runner.probe_media", reject_probe)
    monkeypatch.setattr(
        "lingomux.transcription.faster_runner.discover_python_module",
        fake_discovery,
    )
    monkeypatch.setattr("lingomux.transcription.faster_runner.run_command", fake_run)

    result = transcribe_media_with_faster_whisper(
        media,
        output=tmp_path / "movie.en.srt",
        media_report=report,
        language="en",
        model="small",
        python_executable=python,
        device="cpu",
        compute_type="int8",
    )

    assert result.cue_count == 1


def test_transcription_package_exports_faster_whisper() -> None:
    from lingomux import transcription

    assert (
        transcription.transcribe_media_with_faster_whisper is transcribe_media_with_faster_whisper
    )
    assert "FasterWhisperTranscriptionReport" in transcription.__all__
    assert "FasterWhisperResult" in transcription.__all__
