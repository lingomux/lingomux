from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from lingomux.translation.capabilities import ProviderCapabilities
from lingomux.translation.contracts import TranslationProvider


class CapabilityProvider(TranslationProvider, Protocol):
    @property
    def capabilities(self) -> ProviderCapabilities: ...


@dataclass(frozen=True, slots=True, init=False)
class ProviderRegistry:
    _providers: Mapping[str, CapabilityProvider]

    def __init__(self, providers: Iterable[CapabilityProvider] = ()) -> None:
        indexed: dict[str, CapabilityProvider] = {}
        for provider in providers:
            name = provider.name
            if name in indexed:
                raise ValueError(f"Duplicate translation provider name: {name}")
            if provider.capabilities.name != name:
                raise ValueError(
                    f"Provider name {name!r} does not match capability name "
                    f"{provider.capabilities.name!r}"
                )
            indexed[name] = provider
        object.__setattr__(self, "_providers", MappingProxyType(indexed))

    def lookup(self, name: str) -> CapabilityProvider:
        try:
            return self._providers[name]
        except KeyError as error:
            raise KeyError(f"Unknown translation provider: {name}") from error

    def list(self) -> tuple[ProviderCapabilities, ...]:
        return tuple(provider.capabilities for provider in self._providers.values())
