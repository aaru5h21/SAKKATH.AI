"""OpenAI-compatible provider: URL merging, response parsing and retries.

A fake ``httpx.MockTransport`` stands in for the network so no request leaves
the machine.
"""

from __future__ import annotations

import json

import httpx
import pytest

from sakkath.errors import LLMError, LLMUnavailableError
from sakkath.llm import openai_compat
from sakkath.llm.base import ChatMessage
from sakkath.llm.openai_compat import OpenAICompatProvider


async def _provider(settings, handler):
    settings.llm.base_url = "http://127.0.0.1:9/v1"
    provider = OpenAICompatProvider(settings)
    await provider.start()
    await provider._client.aclose()  # type: ignore[union-attr]
    provider._client = httpx.AsyncClient(  # type: ignore[assignment]
        base_url=settings.llm.base_url,
        transport=httpx.MockTransport(handler),
    )
    return provider


def _completion(*, content="hi", tool_calls=None, finish="stop"):
    message: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "model": "fake-model",
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"total_tokens": 7},
    }


async def test_request_url_keeps_the_base_path(settings):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=_completion())

    provider = await _provider(settings, handler)
    result = await provider.chat([ChatMessage(role="user", content="hello")])
    await provider.close()

    assert seen == ["http://127.0.0.1:9/v1/chat/completions"]
    assert result.text == "hi"
    assert result.model == "fake-model"
    assert result.usage == {"total_tokens": 7}


async def test_tool_calls_are_parsed(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(
            content="", finish="tool_calls",
            tool_calls=[{
                "id": "call_1",
                "type": "function",
                "function": {"name": "get_system_information",
                             "arguments": json.dumps({"detail": "full"})},
            }],
        ))

    provider = await _provider(settings, handler)
    result = await provider.chat([ChatMessage(role="user", content="status")],
                                 tools=[{"type": "function", "function": {"name": "x"}}])
    await provider.close()

    assert result.wants_tools
    assert result.tool_calls[0].id == "call_1"
    assert result.tool_calls[0].name == "get_system_information"
    assert result.tool_calls[0].arguments == {"detail": "full"}


async def test_invalid_tool_arguments_degrade_to_empty(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(
            content=None, finish="tool_calls",
            tool_calls=[{"id": "c", "function": {"name": "t", "arguments": "{not json"}}],
        ))

    provider = await _provider(settings, handler)
    result = await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()

    assert result.tool_calls[0].arguments == {}


async def test_list_content_and_reasoning_fallback(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "fake-model",
            "choices": [{"message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "OK"}],
            }, "finish_reason": "stop"}],
        })

    provider = await _provider(settings, handler)
    result = await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()
    assert result.text == "OK"

    def handler_reasoning(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "fake-model",
            "choices": [{"message": {
                "role": "assistant",
                "content": None,
                "reasoning_content": "Reasoned OK",
            }, "finish_reason": "stop"}],
        })

    provider = await _provider(settings, handler_reasoning)
    result = await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()
    assert result.text == "Reasoned OK"


async def test_transient_errors_are_retried(settings, monkeypatch):
    monkeypatch.setattr(openai_compat, "_BACKOFF_BASE_S", 0.0)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json=_completion(content="recovered"))

    provider = await _provider(settings, handler)
    result = await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()

    assert calls["n"] == 3
    assert result.text == "recovered"


async def test_persistent_outage_raises_unavailable(settings, monkeypatch):
    monkeypatch.setattr(openai_compat, "_BACKOFF_BASE_S", 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="down")

    provider = await _provider(settings, handler)
    with pytest.raises(LLMUnavailableError):
        await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()


async def test_auth_failure_is_a_config_error(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    provider = await _provider(settings, handler)
    with pytest.raises(LLMError) as excinfo:
        await provider.chat([ChatMessage(role="user", content="x")])
    await provider.close()

    assert "credentials" in excinfo.value.message
