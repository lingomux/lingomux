from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.process import CommandResult
from lingomux.transcription.discovery import (
    PythonModuleRuntime,
    discover_python_module,
    parse_python_launcher_output,
    probe_python_module,
)


def test_probe_python_module_reports_installed_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"python")

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(value) for value in arguments)
        assert rendered[-2:] == ("faster_whisper", "faster-whisper")
        assert timeout == 10.0
        return CommandResult(
            args=rendered,
            stdout='{"available":true,"python":"3.12.10","package":"1.2.1"}\n',
            stderr="",
        )

    monkeypatch.setattr("lingomux.transcription.discovery.run_command", fake_run)

    runtime = probe_python_module(
        executable,
        module="faster_whisper",
        distribution="faster-whisper",
    )

    assert runtime is not None
    assert runtime.executable == executable.resolve()
    assert runtime.python_version == "3.12.10"
    assert runtime.package_version == "1.2.1"


def test_probe_python_module_returns_none_when_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"python")

    def fake_missing_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        return CommandResult(
            args=tuple(str(value) for value in arguments),
            stdout='{"available":false,"python":"3.12.10","package":null}',
            stderr="",
        )

    monkeypatch.setattr(
        "lingomux.transcription.discovery.run_command",
        fake_missing_run,
    )

    assert (
        probe_python_module(executable, module="faster_whisper", distribution="faster-whisper")
        is None
    )


@pytest.mark.parametrize("name", ["bad name", "x;print(1)", ""])
def test_probe_python_module_rejects_unsafe_names(tmp_path: Path, name: str) -> None:
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"python")

    with pytest.raises(InvalidInputError, match="name is invalid"):
        probe_python_module(executable, module=name, distribution="package")


def test_parse_python_launcher_output_handles_windows_paths() -> None:
    output = (
        " -V:3.14 *        C:\\Python314\\python.exe\n"
        " -V:3.12          C:\\Program Files\\Python312\\python.exe\n"
    )

    assert parse_python_launcher_output(output) == (
        Path(r"C:\Python314\python.exe"),
        Path(r"C:\Program Files\Python312\python.exe"),
    )


def test_discover_python_module_uses_first_matching_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "first.exe"
    second = tmp_path / "second.exe"
    runtime = PythonModuleRuntime(
        executable=second,
        python_version="3.12",
        package="faster-whisper",
        package_version="1.2.1",
    )

    def candidates() -> tuple[Path, Path]:
        return first, second

    monkeypatch.setattr(
        "lingomux.transcription.discovery._python_candidates",
        candidates,
    )

    def fake_probe(
        executable: Path,
        *,
        module: str,
        distribution: str,
        timeout_seconds: float = 10.0,
    ) -> PythonModuleRuntime | None:
        return runtime if executable == second else None

    monkeypatch.setattr("lingomux.transcription.discovery.probe_python_module", fake_probe)

    assert discover_python_module(module="faster_whisper", distribution="faster-whisper") == runtime
