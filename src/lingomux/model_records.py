from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lingomux.errors import BIDI_CONTROLS, InvalidInputError

MODEL_ROLE = re.compile(r"^[a-z][a-z0-9]*(?:[._:-][a-z0-9]+)*$")
SHA256_DIGEST = re.compile(r"^[0-9a-f]{64}$")
UNPINNED_REVISIONS = frozenset({"head", "latest", "main", "master", "stable"})
MISSING_VALUES = frozenset({"n/a", "none", "unknown", "unspecified"})


def _validated_text(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized or any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"} or character in BIDI_CONTROLS
        for character in normalized
    ):
        raise ValueError(f"{label} must be a trimmed single line")
    return normalized


class ModelRecord(BaseModel):
    """Immutable identity and license metadata for one selected model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str = Field(pattern=MODEL_ROLE.pattern, max_length=100)
    name: str = Field(min_length=1, max_length=500)
    revision: str = Field(min_length=1, max_length=500)
    sha256: str = Field(pattern=SHA256_DIGEST.pattern)
    license: str = Field(min_length=1, max_length=500)

    @field_validator("name", "revision", "license")
    @classmethod
    def validate_text(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "value")
        normalized = _validated_text(value, label=f"model {field_name}")
        if normalized.casefold() in MISSING_VALUES:
            raise ValueError(f"model {field_name} cannot be a missing-value marker")
        return normalized

    @field_validator("revision")
    @classmethod
    def require_pinned_revision(cls, value: str) -> str:
        if value.casefold() in UNPINNED_REVISIONS:
            raise ValueError("model revision must identify an immutable version")
        return value


def require_model_records(
    records: Sequence[ModelRecord],
    *,
    required_roles: Iterable[str],
) -> tuple[ModelRecord, ...]:
    """Validate model records before an automated run starts."""

    frozen = tuple(records)
    roles = [record.role for record in frozen]
    if len(roles) != len(set(roles)):
        raise InvalidInputError("Model record roles must be unique")

    required: set[str] = set()
    for role in required_roles:
        normalized = role.strip()
        if MODEL_ROLE.fullmatch(normalized) is None:
            raise InvalidInputError(f"Invalid required model role: {role}")
        required.add(normalized)

    missing = sorted(required.difference(roles))
    if missing:
        raise InvalidInputError(f"Missing model records for roles: {', '.join(missing)}")
    return frozen
