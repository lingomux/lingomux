import pytest
from pydantic import ValidationError

from lingomux.acquisition.network import ProviderNetworkPolicy, redact_secret
from lingomux.errors import InvalidInputError


def test_network_policy_requires_explicit_consent() -> None:
    policy = ProviderNetworkPolicy()

    with pytest.raises(InvalidInputError, match="--allow-network"):
        policy.require_access("OpenSubtitles")


def test_network_policy_accepts_scoped_access() -> None:
    ProviderNetworkPolicy(allow_network=True).require_access("OpenSubtitles")


@pytest.mark.parametrize("user_agent", ["", "LingoMux", "bad\nagent", "name/"])
def test_network_policy_validates_user_agent(user_agent: str) -> None:
    with pytest.raises(ValidationError):
        ProviderNetworkPolicy(user_agent=user_agent)


def test_secret_redaction_never_returns_the_secret() -> None:
    assert redact_secret("request key=private-value failed", "private-value") == (
        "request key=[redacted] failed"
    )
