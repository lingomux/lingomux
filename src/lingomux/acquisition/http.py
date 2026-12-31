from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from lingomux.acquisition.network import ProviderNetworkPolicy, redact_secret
from lingomux.errors import (
    ExternalToolError,
    InvalidInputError,
    RetryableProviderError,
    sanitize_external_text,
)

RETRYABLE_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class HttpPayload:
    status: int
    final_url: str
    headers: Mapping[str, str]
    content: bytes


class HttpTransport(Protocol):
    def __call__(
        self,
        request: urllib.request.Request,
        *,
        timeout: float,
        maximum_bytes: int,
    ) -> HttpPayload: ...


class ProviderHttpClient:
    def __init__(
        self,
        *,
        provider_name: str,
        policy: ProviderNetworkPolicy,
        allowed_hosts: frozenset[str],
        secret: str | None = None,
        transport: HttpTransport | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.policy = policy
        self.allowed_hosts = frozenset(host.casefold() for host in allowed_hosts)
        self.secret = secret
        self.transport = transport or _urlopen_transport

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, object] | None = None,
    ) -> object:
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        response = self._request(method, url, headers=headers, data=data)
        try:
            return json.loads(response.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ExternalToolError(f"{self.provider_name} returned invalid JSON") from error

    def request_bytes(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
    ) -> HttpPayload:
        return self._request(method, url, headers=headers, data=None)

    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        data: bytes | None,
    ) -> HttpPayload:
        self.policy.require_access(self.provider_name)
        self._validate_url(url)
        request = urllib.request.Request(
            url,
            data=data,
            headers=dict(headers),
            method=method.upper(),
        )
        try:
            response = self.transport(
                request,
                timeout=self.policy.timeout_seconds,
                maximum_bytes=self.policy.maximum_response_bytes,
            )
        except (OSError, urllib.error.URLError) as error:
            detail = redact_secret(sanitize_external_text(str(error)), self.secret)
            raise RetryableProviderError(
                f"{self.provider_name} request failed: {detail}"
            ) from error
        self._validate_url(response.final_url)
        if not 200 <= response.status < 300:
            detail = sanitize_external_text(response.content, limit=500)
            detail = redact_secret(detail, self.secret)
            response_detail = detail or "empty response"
            error_type = (
                RetryableProviderError
                if response.status in RETRYABLE_HTTP_STATUSES
                else ExternalToolError
            )
            raise error_type(
                f"{self.provider_name} returned HTTP {response.status}: {response_detail}"
            )
        if len(response.content) > self.policy.maximum_response_bytes:
            raise ExternalToolError(
                f"{self.provider_name} response exceeds {self.policy.maximum_response_bytes} bytes"
            )
        return response

    def _validate_url(self, url: str) -> None:
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as error:
            raise InvalidInputError(f"{self.provider_name} URL is invalid") from error
        if (
            parsed.scheme.casefold() != "https"
            or parsed.hostname is None
            or parsed.hostname.casefold() not in self.allowed_hosts
            or parsed.username is not None
            or parsed.password is not None
            or (port is not None and port != 443)
        ):
            raise InvalidInputError(f"{self.provider_name} URL is outside its HTTPS host list")


def _urlopen_transport(
    request: urllib.request.Request,
    *,
    timeout: float,
    maximum_bytes: int,
) -> HttpPayload:
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        return HttpPayload(
            status=error.code,
            final_url=error.url,
            headers=dict(error.headers.items()),
            content=error.read(maximum_bytes + 1),
        )
    with response:
        content = response.read(maximum_bytes + 1)
        return HttpPayload(
            status=response.status,
            final_url=response.geturl(),
            headers=dict(response.headers.items()),
            content=content,
        )
