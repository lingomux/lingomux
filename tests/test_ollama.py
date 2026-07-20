import json
from typing import cast

from lingomux.translation import OllamaProvider, TranslationBatch, TranslationText
from lingomux.translation.ollama import JsonObject, build_chat_request


def test_chat_request_uses_schema_and_context() -> None:
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        context_before=[TranslationText(cue_id="1", text="Earlier")],
        cues=[TranslationText(cue_id="2", text="Translate me")],
    )

    request = build_chat_request("test-model", batch)
    messages = cast(list[dict[str, str]], request["messages"])
    task = json.loads(messages[1]["content"])

    assert request["stream"] is False
    assert isinstance(request["format"], dict)
    assert task["context_before"][0]["cue_id"] == "1"
    assert task["cues_to_translate"][0]["cue_id"] == "2"


def test_provider_parses_structured_response() -> None:
    def transport(_url: str, _payload: JsonObject, _timeout: float) -> JsonObject:
        return {
            "message": {
                "role": "assistant",
                "content": '{"translations":[{"cue_id":"2","text":"ترجمه"}]}',
            }
        }

    provider = OllamaProvider(model="test-model", transport=transport)
    batch = TranslationBatch(
        source_language="en",
        target_language="fa",
        cues=[TranslationText(cue_id="2", text="Translate")],
    )

    result = provider.translate(batch)

    assert result.translations[0].text == "ترجمه"
