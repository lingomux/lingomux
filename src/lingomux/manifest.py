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


class PipelineManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = "2"
    created_at: str
    operation: str
    status: str
    source_kind: str
    source_stream_index: int
    source_language: str
    target_language: str
    provider: str
    model: str
    dialogue_register: str
    glossary_sha256: str | None = None
    lint_error_count: int
    lint_warning_count: int
    translation_error_count: int
    translation_warning_count: int
    inputs: list[ArtifactRecord]
    outputs: list[ArtifactRecord]
    tools: list[ToolStatus]
    verification: VerificationReport
    steps: list[str]


def new_manifest_timestamp() -> str:
    return datetime.now(UTC).isoformat()


def artifact_record(path: Path, *, role: str, include_hash: bool) -> ArtifactRecord:
    resolved = path.resolve()
    stat = resolved.stat()
    return ArtifactRecord(
        role=role,
        path=str(resolved),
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
