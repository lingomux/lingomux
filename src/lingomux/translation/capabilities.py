from __future__ import annotations

import math
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProviderOperation(StrEnum):
    LOCAL = "local"
    HOSTED = "hosted"


class LanguageSupportPolicy(StrEnum):
    MODEL_DEPENDENT = "model-dependent"
    ANY_LANGUAGE_PAIR = "any-language-pair"


class ProviderRequestLimits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_cues: int | None = Field(default=None, gt=0)
    max_characters: int | None = Field(default=None, gt=0)
    max_utf8_bytes: int | None = Field(default=None, gt=0)


class ProviderRetryPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_attempts: int = Field(ge=1, le=10)
    initial_delay_seconds: float = Field(ge=0)
    max_delay_seconds: float = Field(ge=0)

    @model_validator(mode="after")
    def validate_delay_cap(self) -> ProviderRetryPolicy:
        if not math.isfinite(self.initial_delay_seconds) or not math.isfinite(
            self.max_delay_seconds
        ):
            raise ValueError("Retry delays must be finite")
        if self.max_delay_seconds < self.initial_delay_seconds:
            raise ValueError("Retry delay cap cannot be below the initial delay")
        return self


class ProviderContractVersions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_version: str = Field(min_length=1)
    response_schema_version: str = Field(min_length=1)


class ProviderCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, pattern=r"^[a-z][a-z0-9-]*$")
    operation: ProviderOperation
    structured_output: bool
    language_support: LanguageSupportPolicy
    request_limits: ProviderRequestLimits = ProviderRequestLimits()
    retry_policy: ProviderRetryPolicy | None = None
    requires_network_consent: bool
    contracts: ProviderContractVersions
