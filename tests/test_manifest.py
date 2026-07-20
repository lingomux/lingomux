from pathlib import Path

import pytest

from lingomux.doctor import ToolStatus
from lingomux.errors import InvalidInputError
from lingomux.manifest import (
    PipelineManifest,
    artifact_record,
    file_sha256,
    glossary_sha256,
    write_manifest,
)
from lingomux.media.verify import VerificationReport


def test_artifact_and_glossary_hashes(tmp_path: Path) -> None:
    artifact = tmp_path / "sample.txt"
    artifact.write_text("sample", encoding="utf-8")

    record = artifact_record(artifact, role="fixture", include_hash=True)

    assert record.size_bytes == 6
    assert record.sha256 == file_sha256(artifact)
    assert glossary_sha256({"Captain": "کاپیتان"}) is not None
    assert glossary_sha256({}) is None


def test_write_manifest_requires_explicit_overwrite(tmp_path: Path) -> None:
    artifact = tmp_path / "input.txt"
    artifact.write_text("input", encoding="utf-8")
    manifest = PipelineManifest(
        created_at="2026-07-20T00:00:00+00:00",
        operation="test",
        status="complete",
        source_kind="embedded-text",
        source_stream_index=2,
        source_language="en",
        target_language="fa",
        provider="test",
        model="test-model",
        dialogue_register="natural dialogue",
        lint_error_count=0,
        lint_warning_count=0,
        translation_error_count=0,
        translation_warning_count=0,
        inputs=[artifact_record(artifact, role="input", include_hash=False)],
        outputs=[],
        tools=[ToolStatus(name="ffmpeg", required=True, available=True)],
        verification=VerificationReport(input_stream_count=1, output_stream_count=2),
        steps=["test"],
    )
    output = tmp_path / "job.json"

    write_manifest(manifest, output)

    with pytest.raises(InvalidInputError, match="already exists"):
        write_manifest(manifest, output)
