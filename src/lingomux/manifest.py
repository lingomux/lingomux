from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.doctor import ToolStatus
from lingomux.errors import InvalidInputError
from lingomux.media.verify import VerificationReport
from lingomux.paths import prepare_output, temporary_sibling


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: str
    path: str
    size_bytes: int
    sha256: str | None = None


class ToolRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    required: bool
    available: bool
    version: str | None = None


class PipelineManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = "3"
    created_at: str
    operation: str
    status: str
    source_kind: str
    source_stream_index: int
    source_language: str
    target_language: str
    subtitle_title: str
    subtitle_default: bool
    subtitle_forced: bool
    provider: str
    model: str
    dialogue_register: str
    max_batch_cues: int
    context_cues: int
    scene_gap_us: int
    hash_media_streams: bool
    hash_artifacts: bool
    decode_seconds: float
    lingomux_version: str
    python_version: str
    operating_system: str
    glossary_sha256: str | None = None
    lint_error_count: int
    lint_warning_count: int
    translation_error_count: int
    translation_warning_count: int
    inputs: list[ArtifactRecord]
    outputs: list[ArtifactRecord]
    tools: list[ToolRecord]
    verification: VerificationReport
    steps: list[str]


def new_manifest_timestamp() -> str:
    return datetime.now(UTC).isoformat()


def tool_record(status: ToolStatus) -> ToolRecord:
    return ToolRecord(
        name=status.name,
        required=status.required,
        available=status.available,
        version=status.version,
    )


def artifact_record(
    path: Path,
    *,
    role: str,
    include_hash: bool,
    recorded_path: Path | None = None,
) -> ArtifactRecord:
    resolved = path.resolve()
    stat = resolved.stat()
    return ArtifactRecord(
        role=role,
        path=str((recorded_path or resolved).resolve()),
        size_bytes=stat.st_size,
        sha256=file_sha256(resolved) if include_hash else None,
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def glossary_sha256(glossary: dict[str, str]) -> str | None:
    if not glossary:
        return None
    content = json.dumps(
        glossary,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def write_manifest(
    manifest: PipelineManifest,
    path: Path,
    *,
    overwrite: bool = False,
) -> Path:
    target = prepare_output(path, overwrite=overwrite, suffix=".json")
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(
            manifest.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, target)
    except OSError as error:
        if temporary.exists():
            temporary.unlink()
        raise InvalidInputError(f"Cannot write job manifest: {target}") from error
    return target
