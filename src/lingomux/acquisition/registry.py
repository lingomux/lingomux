from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from lingomux.acquisition.provider import (
    AcquisitionProviderIdentity,
    AcquisitionRequestLimits,
    ProviderId,
    SubtitleAcquisitionProvider,
    SubtitleCandidate,
    SubtitleSearchRequest,
)


class AcquisitionCacheDescriptor(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: ProviderId
    operation: Literal["search", "download"]
    key: str = Field(
        min_length=64,
        max_length=200,
        pattern=r"^acq:(?:search|download):[a-z][a-z0-9-]*:v[1-9][0-9]{0,5}:[0-9a-f]{64}$",
    )
    expires_after_seconds: int = Field(ge=0, le=604_800)

    @property
    def cacheable(self) -> bool:
        return self.expires_after_seconds > 0


@dataclass(frozen=True, slots=True, init=False)
class AcquisitionProviderRegistry:
    _providers: Mapping[str, SubtitleAcquisitionProvider]

    def __init__(self, providers: Iterable[SubtitleAcquisitionProvider] = ()) -> None:
        indexed: dict[str, SubtitleAcquisitionProvider] = {}
        for provider in providers:
            provider_id = provider.identity.provider_id
            if provider_id in indexed:
                raise ValueError(f"Duplicate acquisition provider ID: {provider_id}")
            indexed[provider_id] = provider
        object.__setattr__(self, "_providers", MappingProxyType(indexed))

    def lookup(self, provider_id: str) -> SubtitleAcquisitionProvider:
        normalized = provider_id.strip().casefold().replace("_", "-")
        try:
            return self._providers[normalized]
        except KeyError as error:
            raise KeyError(f"Unknown acquisition provider: {provider_id}") from error

    def list(self) -> tuple[AcquisitionProviderIdentity, ...]:
        return tuple(provider.identity for provider in self._providers.values())

    def search_cache(
        self,
        provider_id: str,
        request: SubtitleSearchRequest,
    ) -> AcquisitionCacheDescriptor:
        provider = self.lookup(provider_id)
        identity = provider.identity
        if not identity.capabilities.search:
            raise ValueError(
                f"Acquisition provider does not support search: {identity.provider_id}"
            )
        policy = identity.capabilities.cache_policy
        return _cache_descriptor(
            identity.provider_id,
            "search",
            policy.key_version,
            policy.search_ttl_seconds,
            request.model_dump(mode="json"),
        )

    def download_cache(
        self,
        candidate: SubtitleCandidate,
        *,
        limits: AcquisitionRequestLimits,
    ) -> AcquisitionCacheDescriptor:
        provider = self.lookup(candidate.provider_id)
        identity = provider.identity
        if not identity.capabilities.download:
            raise ValueError(
                f"Acquisition provider does not support download: {identity.provider_id}"
            )
        policy = identity.capabilities.cache_policy
        return _cache_descriptor(
            identity.provider_id,
            "download",
            policy.key_version,
            policy.download_ttl_seconds,
            {
                "candidate_id": candidate.candidate_id,
                "max_download_bytes": limits.max_download_bytes,
            },
        )


def _cache_descriptor(
    provider_id: str,
    operation: Literal["search", "download"],
    key_version: str,
    expires_after_seconds: int,
    payload: object,
) -> AcquisitionCacheDescriptor:
    document = {
        "key_version": key_version,
        "operation": operation,
        "payload": payload,
        "provider_id": provider_id,
    }
    encoded = json.dumps(
        document,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return AcquisitionCacheDescriptor(
        provider_id=provider_id,
        operation=operation,
        key=f"acq:{operation}:{provider_id}:{key_version}:{digest}",
        expires_after_seconds=expires_after_seconds,
    )
