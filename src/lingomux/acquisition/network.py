from __future__ import annotations

import math
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lingomux.errors import InvalidInputError

USER_AGENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,99}/[A-Za-z0-9][A-Za-z0-9._-]{0,49}$")


class ProviderNetworkPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    allow_network: bool = False
    timeout_seconds: float = Field(default=30.0, gt=0, le=300, allow_inf_nan=False)
    maximum_response_bytes: int = Field(default=5_000_000, gt=0, le=100_000_000)
    user_agent: str = "LingoMux/0.1"

    @field_validator("user_agent")
    @classmethod
    def validate_user_agent(cls, value: str) -> str:
        normalized = value.strip()
        if USER_AGENT.fullmatch(normalized) is None:
            raise ValueError("provider user agent must use the name/version form")
        return normalized

    def require_access(self, provider_name: str) -> None:
        if not self.allow_network:
            raise InvalidInputError(
                f"{provider_name} network access is disabled; pass --allow-network"
            )


def validate_network_timeout(value: float) -> float:
    if not math.isfinite(value) or not 0 < value <= 300:
        raise InvalidInputError("Provider timeout must be a finite number from 0 to 300 seconds")
    return value


def redact_secret(value: str, secret: str | None) -> str:
    if not secret:
        return value
    return value.replace(secret, "[redacted]")
