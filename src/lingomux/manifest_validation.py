from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, cast

import jsonschema
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, field_serializer

from lingomux.manifest import (
    ArtifactRecord,
    JobManifest,
    JobStatus,
    ManifestPathMode,
    PipelineManifest,
    file_sha256,
    read_job_manifest_schema,
    read_manifest_schema,
)

MAXIMUM_MANIFEST_BYTES = 5_000_000
SHA256_DIGEST = re.compile(r"^[0-9a-f]{64}$")
SALTED_PATH = re.compile(r"^sha256:[0-9a-f]{64}$")


class ManifestVerificationIssue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    message: str


def _freeze_issues(
    value: Sequence[ManifestVerificationIssue],
) -> Sequence[ManifestVerificationIssue]:
    return tuple(value)


ImmutableManifestIssues = Annotated[
    Sequence[ManifestVerificationIssue], AfterValidator(_freeze_issues)
]


class ManifestVerificationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    manifest_path: str
    schema_version: str | None = None
    artifact_files_checked: int = 0
    artifact_hashes_checked: int = 0
    artifact_files_skipped: int = 0
    tool_records_checked: int = 0
    issues: ImmutableManifestIssues = Field(default_factory=tuple, validate_default=True)

    @field_serializer("issues")
    def serialize_issues(
        self,
        value: Sequence[ManifestVerificationIssue],
    ) -> list[ManifestVerificationIssue]:
        return list(value)

    @property
    def passed(self) -> bool:
        return not self.issues


def verify_manifest(
    path: Path,
    *,
    verify_artifacts: bool = True,
) -> ManifestVerificationReport:
    resolved = path.resolve()
    parsed = _read_manifest_document(resolved)
    if isinstance(parsed, ManifestVerificationIssue):
        return ManifestVerificationReport(manifest_path=str(resolved), issues=[parsed])

    schema_version = parsed.get("schema_version")
    rendered_version = schema_version if isinstance(schema_version, str) else None
    try:
        if schema_version == "3":
            schema = read_manifest_schema()
            manifest: PipelineManifest | JobManifest = PipelineManifest.model_validate(parsed)
        elif schema_version == "4":
            schema = read_job_manifest_schema()
            manifest = JobManifest.model_validate(parsed)
        else:
            raise ValueError("unsupported manifest schema version")
        jsonschema.validate(
            parsed,
            schema,
            cls=jsonschema.Draft202012Validator,
        )
    except (jsonschema.SchemaError, jsonschema.ValidationError, ValidationError, ValueError):
        return ManifestVerificationReport(
            manifest_path=str(resolved),
            schema_version=rendered_version,
            issues=[
                ManifestVerificationIssue(
                    code="manifest-schema",
                    message="Manifest does not match a supported published schema",
                )
            ],
        )

    issues = _internal_issues(manifest)
    files_checked = 0
    hashes_checked = 0
    files_skipped = 0
    if verify_artifacts:
        for artifact in (*manifest.inputs, *manifest.outputs):
            artifact_path = _artifact_path(resolved, artifact, manifest.path_privacy_mode)
            if artifact_path is None:
                files_skipped += 1
                continue
            files_checked += 1
            artifact_issues, hash_checked = _artifact_issues(artifact, artifact_path)
            issues.extend(artifact_issues)
            hashes_checked += int(hash_checked)

    return ManifestVerificationReport(
        manifest_path=str(resolved),
        schema_version=manifest.schema_version,
        artifact_files_checked=files_checked,
        artifact_hashes_checked=hashes_checked,
        artifact_files_skipped=files_skipped,
        tool_records_checked=len(manifest.tools),
        issues=issues,
    )


def _read_manifest_document(path: Path) -> dict[str, object] | ManifestVerificationIssue:
    try:
        with path.open("rb") as source:
            content = source.read(MAXIMUM_MANIFEST_BYTES + 1)
    except OSError:
        return ManifestVerificationIssue(
            code="manifest-read",
            message="Manifest cannot be read",
        )
    if len(content) > MAXIMUM_MANIFEST_BYTES:
        return ManifestVerificationIssue(
            code="manifest-size",
            message=f"Manifest exceeds the {MAXIMUM_MANIFEST_BYTES} byte limit",
        )
    try:
        value = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ManifestVerificationIssue(
            code="manifest-json",
            message="Manifest is not a valid UTF-8 JSON document",
        )
    if not isinstance(value, dict):
        return ManifestVerificationIssue(
            code="manifest-json",
            message="Manifest root must be a JSON object",
        )
    return cast(dict[str, object], value)


def _internal_issues(
    manifest: PipelineManifest | JobManifest,
) -> list[ManifestVerificationIssue]:
    issues: list[ManifestVerificationIssue] = []
    artifact_roles = [artifact.role for artifact in (*manifest.inputs, *manifest.outputs)]
    duplicate_roles = sorted(role for role, count in Counter(artifact_roles).items() if count > 1)
    if duplicate_roles:
        issues.append(
            ManifestVerificationIssue(
                code="manifest-artifact-roles",
                message=f"Artifact roles are duplicated: {', '.join(duplicate_roles)}",
            )
        )
    tool_names = [tool.name for tool in manifest.tools]
    duplicate_tools = sorted(name for name, count in Counter(tool_names).items() if count > 1)
    if duplicate_tools:
        issues.append(
            ManifestVerificationIssue(
                code="manifest-tools",
                message=f"Tool records are duplicated: {', '.join(duplicate_tools)}",
            )
        )
    unavailable = sorted(
        tool.name for tool in manifest.tools if tool.required and not tool.available
    )
    if manifest.status == "complete" and unavailable:
        issues.append(
            ManifestVerificationIssue(
                code="manifest-tools",
                message=f"Completed job lists unavailable required tools: {', '.join(unavailable)}",
            )
        )
    if isinstance(manifest, PipelineManifest) and not manifest.verification.passed:
        issues.append(
            ManifestVerificationIssue(
                code="manifest-status",
                message="Completed job contains failed media verification",
            )
        )
    if isinstance(manifest, PipelineManifest):
        if len(manifest.steps) != len(set(manifest.steps)):
            issues.append(
                ManifestVerificationIssue(
                    code="manifest-steps",
                    message="Manifest stage names must be unique",
                )
            )
        for count_name in (
            "lint_error_count",
            "lint_warning_count",
            "translation_error_count",
            "translation_warning_count",
        ):
            if cast(int, getattr(manifest, count_name)) < 0:
                issues.append(
                    ManifestVerificationIssue(
                        code="manifest-count",
                        message=f"Manifest count {count_name} cannot be negative",
                    )
                )
    elif (
        manifest.status is JobStatus.COMPLETE
        and manifest.verification is not None
        and not manifest.verification.passed
    ):
        issues.append(
            ManifestVerificationIssue(
                code="manifest-status",
                message="Completed job contains failed media verification",
            )
        )
    issues.extend(_path_mode_issues(manifest))
    return issues


def _path_mode_issues(
    manifest: PipelineManifest | JobManifest,
) -> list[ManifestVerificationIssue]:
    issues: list[ManifestVerificationIssue] = []
    for artifact in (*manifest.inputs, *manifest.outputs):
        valid = True
        if manifest.path_privacy_mode is ManifestPathMode.ABSOLUTE:
            valid = Path(artifact.path).is_absolute()
        elif manifest.path_privacy_mode is ManifestPathMode.RELATIVE:
            artifact_path = Path(artifact.path)
            valid = not artifact_path.is_absolute() and artifact_path.name == artifact.path
        else:
            valid = SALTED_PATH.fullmatch(artifact.path) is not None
        if not valid:
            issues.append(
                ManifestVerificationIssue(
                    code="manifest-path",
                    message=f"Artifact {artifact.role} does not match the manifest path mode",
                )
            )
        if artifact.sha256 is not None and SHA256_DIGEST.fullmatch(artifact.sha256) is None:
            issues.append(
                ManifestVerificationIssue(
                    code="manifest-hash-format",
                    message=f"Artifact {artifact.role} has an invalid SHA-256 value",
                )
            )
    return issues


def _artifact_path(
    manifest_path: Path,
    artifact: ArtifactRecord,
    mode: ManifestPathMode,
) -> Path | None:
    if mode is ManifestPathMode.SALTED:
        return None
    if mode is ManifestPathMode.RELATIVE:
        relative = Path(artifact.path)
        if relative.is_absolute() or relative.name != artifact.path:
            return None
        return manifest_path.parent / relative
    return Path(artifact.path)


def _artifact_issues(
    artifact: ArtifactRecord,
    path: Path,
) -> tuple[list[ManifestVerificationIssue], bool]:
    if not path.is_file():
        return (
            [
                ManifestVerificationIssue(
                    code="artifact-missing",
                    message=f"Artifact {artifact.role} is missing",
                )
            ],
            False,
        )
    issues: list[ManifestVerificationIssue] = []
    try:
        size_bytes = path.stat().st_size
    except OSError:
        return (
            [
                ManifestVerificationIssue(
                    code="artifact-read",
                    message=f"Artifact {artifact.role} cannot be read",
                )
            ],
            False,
        )
    if size_bytes != artifact.size_bytes:
        issues.append(
            ManifestVerificationIssue(
                code="artifact-size",
                message=f"Artifact {artifact.role} size does not match the manifest",
            )
        )
    hash_checked = (
        artifact.sha256 is not None and SHA256_DIGEST.fullmatch(artifact.sha256) is not None
    )
    if hash_checked:
        try:
            actual_hash = file_sha256(path)
        except OSError:
            issues.append(
                ManifestVerificationIssue(
                    code="artifact-read",
                    message=f"Artifact {artifact.role} cannot be read",
                )
            )
            return issues, False
        if actual_hash != artifact.sha256:
            issues.append(
                ManifestVerificationIssue(
                    code="artifact-hash",
                    message=f"Artifact {artifact.role} hash does not match the manifest",
                )
            )
    return issues, hash_checked
