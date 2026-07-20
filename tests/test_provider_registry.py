from __future__ import annotations

import pytest
from pydantic import ValidationError

from lingomux.translation import (
    LanguageSupportPolicy,
    OllamaProvider,
    ProviderCapabilities,
    ProviderContractVersions,
    ProviderOperation,
    ProviderRegistry,
    ProviderRequestLimits,
    ProviderRetryPolicy,
    TranslationBatch,
    TranslationResult,
)


class FixtureProvider:
    def __init__(self, name: str, *, capability_name: str | None = None) -> None:
        self._name = name
        self._capabilities = ProviderCapabilities(
            name=capability_name or name,
            operation=ProviderOperation.LOCAL,
            structured_output=True,
            language_support=LanguageSupportPolicy.ANY_LANGUAGE_PAIR,
            request_limits=ProviderRequestLimits(max_cues=10),
            requires_network_consent=False,
            contracts=ProviderContractVersions(
                prompt_version="fixture-prompt-v1",
                response_schema_version="fixture-result-v1",
            ),
        )

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        del batch
        return TranslationResult(translations=[])


def test_ollama_reports_accurate_capabilities() -> None:
    capabilities = OllamaProvider(model="fixture-model").capabilities

    assert capabilities.name == "ollama"
    assert capabilities.operation is ProviderOperation.LOCAL
    assert capabilities.structured_output
    assert capabilities.language_support is LanguageSupportPolicy.MODEL_DEPENDENT
    assert capabilities.request_limits == ProviderRequestLimits()
    assert capabilities.retry_policy == ProviderRetryPolicy(
        max_attempts=3,
        initial_delay_seconds=0.25,
        max_delay_seconds=2.0,
    )
    assert capabilities.requires_network_consent
    assert capabilities.contracts.prompt_version == "ollama-subtitle-v2"
    assert capabilities.contracts.response_schema_version == "translation-result-v1"


def test_capabilities_and_limits_are_frozen() -> None:
    capabilities = FixtureProvider("fixture").capabilities

    with pytest.raises(ValidationError):
        capabilities.structured_output = False
    with pytest.raises(ValidationError):
        capabilities.request_limits.max_cues = 20


def test_request_limits_reject_nonpositive_values() -> None:
    with pytest.raises(ValidationError):
        ProviderRequestLimits(max_cues=0)


def test_retry_policy_rejects_delay_above_cap() -> None:
    with pytest.raises(ValidationError, match="delay cap"):
        ProviderRetryPolicy(
            max_attempts=3,
            initial_delay_seconds=2.0,
            max_delay_seconds=1.0,
        )


@pytest.mark.parametrize("delay", [float("nan"), float("inf")])
def test_retry_policy_rejects_nonfinite_delays(delay: float) -> None:
    with pytest.raises(ValidationError):
        ProviderRetryPolicy(
            max_attempts=3,
            initial_delay_seconds=delay,
            max_delay_seconds=delay,
        )


def test_registry_preserves_order_and_supports_lookup() -> None:
    first = FixtureProvider("first")
    second = FixtureProvider("second")
    registry = ProviderRegistry([first, second])

    assert registry.lookup("first") is first
    assert [capability.name for capability in registry.list()] == ["first", "second"]
    assert isinstance(registry.lookup("second"), FixtureProvider)


def test_registry_rejects_duplicate_names() -> None:
    with pytest.raises(ValueError, match="Duplicate translation provider name"):
        ProviderRegistry([FixtureProvider("same"), FixtureProvider("same")])


def test_registry_rejects_capability_name_mismatch() -> None:
    provider = FixtureProvider("provider", capability_name="other")

    with pytest.raises(ValueError, match="does not match capability name"):
        ProviderRegistry([provider])


def test_registry_instances_do_not_share_state() -> None:
    populated = ProviderRegistry([FixtureProvider("fixture")])
    empty = ProviderRegistry()

    assert [capability.name for capability in populated.list()] == ["fixture"]
    assert empty.list() == ()
    with pytest.raises(KeyError, match="Unknown translation provider"):
        empty.lookup("fixture")
