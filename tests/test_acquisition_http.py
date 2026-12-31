import io
import urllib.error
import urllib.request
from email.message import Message

import pytest
from pytest import MonkeyPatch

from lingomux.acquisition.http import HttpPayload, ProviderHttpClient
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.errors import ExternalToolError, InvalidInputError, RetryableProviderError


def test_provider_http_client_reads_bounded_json() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        assert request.full_url == "https://api.example.com/search"
        assert timeout == 10
        assert maximum_bytes == 1_000
        return HttpPayload(
            status=200,
            final_url=request.full_url,
            headers={"content-type": "application/json"},
            content=b'{"data":[1,2]}',
        )

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(
            allow_network=True,
            timeout_seconds=10,
            maximum_response_bytes=1_000,
        ),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    assert client.request_json("GET", "https://api.example.com/search", headers={}) == {
        "data": [1, 2]
    }


def test_provider_http_client_returns_bounded_bytes() -> None:
    payload = HttpPayload(
        status=200,
        final_url="https://api.example.com/subtitle.srt",
        headers={"content-type": "application/x-subrip"},
        content=b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
    )

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        assert request.full_url.endswith("subtitle.srt")
        assert timeout > 0
        assert maximum_bytes >= len(payload.content)
        return payload

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    result = client.request_bytes(
        "GET",
        "https://api.example.com/subtitle.srt",
        headers={},
    )

    assert result == payload


def test_provider_http_client_rejects_redirect_host() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        return HttpPayload(
            status=200,
            final_url="https://evil.example/result",
            headers={},
            content=b"{}",
        )

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    with pytest.raises(InvalidInputError, match="host list"):
        client.request_json("GET", "https://api.example.com/search", headers={})


def test_provider_http_client_redacts_error_secret() -> None:
    secret = "private-key-value"

    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        return HttpPayload(
            status=401,
            final_url=request.full_url,
            headers={},
            content=f"bad key {secret}".encode(),
        )

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        secret=secret,
        transport=transport,
    )

    with pytest.raises(ExternalToolError) as captured:
        client.request_json("GET", "https://api.example.com/search", headers={})

    assert secret not in str(captured.value)
    assert "[redacted]" in str(captured.value)


def test_provider_http_client_marks_connection_failures_retryable() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        raise OSError("temporary connection failure")

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    with pytest.raises(RetryableProviderError, match="temporary connection failure"):
        client.request_json("GET", "https://api.example.com/search", headers={})


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
def test_provider_http_client_marks_temporary_statuses_retryable(status: int) -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        return HttpPayload(
            status=status,
            final_url=request.full_url,
            headers={},
            content=b"try later",
        )

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    with pytest.raises(RetryableProviderError, match=f"HTTP {status}"):
        client.request_json("GET", "https://api.example.com/search", headers={})


def test_provider_http_client_keeps_client_errors_permanent() -> None:
    def transport(
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload:
        return HttpPayload(
            status=400,
            final_url=request.full_url,
            headers={},
            content=b"bad request",
        )

    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
        transport=transport,
    )

    with pytest.raises(ExternalToolError) as captured:
        client.request_json("GET", "https://api.example.com/search", headers={})

    assert not isinstance(captured.value, RetryableProviderError)


def test_urlopen_client_keeps_http_errors_permanent(monkeypatch: MonkeyPatch) -> None:
    def reject_request(*_args: object, **_kwargs: object) -> None:
        headers = Message()
        headers["Content-Type"] = "application/json"
        raise urllib.error.HTTPError(
            "https://api.example.com/search",
            401,
            "Unauthorized",
            headers,
            io.BytesIO(b"invalid credentials"),
        )

    monkeypatch.setattr(urllib.request, "urlopen", reject_request)
    client = ProviderHttpClient(
        provider_name="Example",
        policy=ProviderNetworkPolicy(allow_network=True),
        allowed_hosts=frozenset({"api.example.com"}),
    )

    with pytest.raises(ExternalToolError, match="HTTP 401: invalid credentials") as captured:
        client.request_json("GET", "https://api.example.com/search", headers={})

    assert not isinstance(captured.value, RetryableProviderError)
