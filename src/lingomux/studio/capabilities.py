from __future__ import annotations

import os
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from lingomux.doctor import collect_tool_status
from lingomux.errors import LingoMuxError
from lingomux.process import find_executable
from lingomux.transcription.discovery import discover_python_module


class CapabilityKind(StrEnum):
    CREDENTIAL = "credential"
    EXECUTABLE = "executable"
    PYTHON = "python"


class StudioCapability(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    capability_id: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    label: str = Field(min_length=1, max_length=100)
    kind: CapabilityKind
    available: bool
    required: bool = False
    detail: str | None = Field(default=None, max_length=500)


def collect_studio_capabilities() -> tuple[StudioCapability, ...]:
    capabilities = [
        StudioCapability(
            capability_id=status.name,
            label=status.name,
            kind=CapabilityKind.EXECUTABLE,
            available=status.available,
            required=status.required,
            detail=status.version,
        )
        for status in collect_tool_status()
    ]
    known = {item.capability_id for item in capabilities}
    for name, label in (("tesseract", "Tesseract OCR"), ("ollama", "Ollama")):
        if name in known:
            continue
        executable = find_executable(name)
        capabilities.append(
            StudioCapability(
                capability_id=name,
                label=label,
                kind=CapabilityKind.EXECUTABLE,
                available=executable is not None,
                detail=str(executable) if executable is not None else None,
            )
        )
    capabilities.extend(
        (
            _python_capability(
                "faster-whisper",
                "faster-whisper",
                module="faster_whisper",
                distribution="faster-whisper",
            ),
            _python_capability(
                "whisperx",
                "WhisperX",
                module="whisperx",
                distribution="whisperx",
            ),
            StudioCapability(
                capability_id="opensubtitles-key",
                label="OpenSubtitles API key",
                kind=CapabilityKind.CREDENTIAL,
                available=bool(os.environ.get("OPENSUBTITLES_API_KEY")),
            ),
        )
    )
    return tuple(capabilities)


def _python_capability(
    capability_id: str,
    label: str,
    *,
    module: str,
    distribution: str,
) -> StudioCapability:
    try:
        runtime = discover_python_module(module=module, distribution=distribution)
    except LingoMuxError:
        runtime = None
    detail = None
    if runtime is not None:
        detail = f"{runtime.package} {runtime.package_version} on Python {runtime.python_version}"
    return StudioCapability(
        capability_id=capability_id,
        label=label,
        kind=CapabilityKind.PYTHON,
        available=runtime is not None,
        detail=detail,
    )
