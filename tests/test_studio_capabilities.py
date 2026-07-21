from pathlib import Path

import pytest

from lingomux.doctor import ToolStatus
from lingomux.studio import CapabilityKind, collect_studio_capabilities
from lingomux.transcription.discovery import PythonModuleRuntime


def test_capabilities_report_tools_and_python_runtimes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "lingomux.studio.capabilities.collect_tool_status",
        lambda: [
            ToolStatus(
                name="ffmpeg",
                required=True,
                available=True,
                version="ffmpeg 8.0",
            )
        ],
    )

    def find(name: str) -> Path | None:
        return Path(f"C:/{name}.exe") if name == "tesseract" else None

    monkeypatch.setattr("lingomux.studio.capabilities.find_executable", find)

    def discover(*, module: str, distribution: str) -> PythonModuleRuntime | None:
        if module != "faster_whisper":
            return None
        return PythonModuleRuntime(
            executable=Path("C:/Python/python.exe"),
            python_version="3.12",
            package=distribution,
            package_version="1.2.1",
        )

    monkeypatch.setattr("lingomux.studio.capabilities.discover_python_module", discover)
    monkeypatch.setenv("OPENSUBTITLES_API_KEY", "example-key")

    capabilities = {item.capability_id: item for item in collect_studio_capabilities()}

    assert capabilities["ffmpeg"].required is True
    assert capabilities["tesseract"].available is True
    assert capabilities["faster-whisper"].kind is CapabilityKind.PYTHON
    assert capabilities["faster-whisper"].available is True
    assert capabilities["whisperx"].available is False
    assert capabilities["opensubtitles-key"].available is True


def test_capabilities_never_return_credential_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_tools() -> list[ToolStatus]:
        return []

    def no_executable(_name: str) -> Path | None:
        return None

    def no_runtime(*, module: str, distribution: str) -> PythonModuleRuntime | None:
        assert module
        assert distribution
        return None

    monkeypatch.setattr("lingomux.studio.capabilities.collect_tool_status", no_tools)
    monkeypatch.setattr("lingomux.studio.capabilities.find_executable", no_executable)
    monkeypatch.setattr("lingomux.studio.capabilities.discover_python_module", no_runtime)
    monkeypatch.setenv("OPENSUBTITLES_API_KEY", "private-value")

    payload = [item.model_dump(mode="json") for item in collect_studio_capabilities()]

    assert "private-value" not in str(payload)
