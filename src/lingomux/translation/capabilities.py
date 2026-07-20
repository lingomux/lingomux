from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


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
    requires_network_consent: bool
    contracts: ProviderContractVersions
