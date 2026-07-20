from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import cast

from pydantic import ValidationError

from lingomux.errors import ExternalToolError, ProviderResponseError
from lingomux.translation.contracts import TranslationBatch, TranslationResult

JsonObject = dict[str, object]
Transport = Callable[[str, JsonObject, float], JsonObject]

SYSTEM_PROMPT = """You translate film and television subtitles.
Preserve meaning, intent, register, names, numbers, and recurring terms.
Use a natural target-language expression when word-for-word translation would sound wrong.
Translate only the requested cues.
Context cues are reference material and must not appear in the output.
Return every requested cue ID exactly once.
Do not add notes or change cue IDs."""


class OllamaProvider:
    def __init__(
        self,
        *,
        model: str,
        base_url: str = "http://127.0.0.1:11434",
        timeout_seconds: float = 120.0,
        transport: Transport | None = None,
    ) -> None:
        if not model.strip():
            raise ValueError("Ollama model cannot be empty")
        parsed_url = urllib.parse.urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise ValueError("Ollama base URL must be an HTTP or HTTPS address")
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._transport = transport or post_json

    @property
    def name(self) -> str:
        return "ollama"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        payload = build_chat_request(self.model, batch)
        response = self._transport(
            f"{self.base_url}/api/chat",
            payload,
            self.timeout_seconds,
        )
        message = response.get("message")
        if not isinstance(message, dict):
            raise ProviderResponseError("Ollama response has no message object")
        message_object = cast(dict[object, object], message)
        content = message_object.get("content")
        if not isinstance(content, str):
            raise ProviderResponseError("Ollama response has no message content")
        try:
            return TranslationResult.model_validate_json(content)
        except ValidationError as error:
            raise ProviderResponseError(
                "Ollama returned an invalid translation document"
            ) from error


def build_chat_request(model: str, batch: TranslationBatch) -> JsonObject:
    schema = TranslationResult.model_json_schema()
    task = {
        "source_language": batch.source_language,
        "target_language": batch.target_language,
        "register": batch.dialogue_register,
        "glossary": batch.glossary,
        "context_before": [item.model_dump(mode="json") for item in batch.context_before],
        "cues_to_translate": [item.model_dump(mode="json") for item in batch.cues],
        "context_after": [item.model_dump(mode="json") for item in batch.context_after],
        "response_schema": schema,
    }
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(task, ensure_ascii=False)},
        ],
        "format": schema,
        "stream": False,
        "options": {"temperature": 0},
    }


def post_json(url: str, payload: JsonObject, timeout: float) -> JsonObject:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw_body = response.read(5_000_001)
    except urllib.error.HTTPError as error:
        detail = error.read(501).decode("utf-8", errors="replace")[:500]
        raise ExternalToolError(f"Ollama returned HTTP {error.code}: {detail}") from error
    except urllib.error.URLError as error:
        raise ExternalToolError(f"Cannot reach Ollama at {url}: {error.reason}") from error
    if len(raw_body) > 5_000_000:
        raise ProviderResponseError("Ollama response exceeds the 5 MB limit")
    try:
        body = raw_body.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ProviderResponseError("Ollama response is not valid UTF-8") from error
    try:
        parsed: object = json.loads(body)
    except json.JSONDecodeError as error:
        raise ProviderResponseError("Ollama returned invalid JSON") from error
    if not isinstance(parsed, dict):
        raise ProviderResponseError("Ollama returned an unexpected response")
    raw = cast(dict[object, object], parsed)
    return {str(key): value for key, value in raw.items()}
