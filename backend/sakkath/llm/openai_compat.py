"""OpenAI-compatible chat-completions provider.

Works against:
  * OpenAI            → ``base_url=https://api.openai.com/v1`` + ``$OPENAI_API_KEY``
  * Ollama            → ``base_url=http://127.0.0.1:11434/v1``  (no key needed)
  * LM Studio / vLLM  → their local ``/v1`` endpoints

Configuration required: ``llm.base_url``, ``llm.model`` and the API key named by
``llm.api_key_env`` for remote endpoints. Local endpoints without a key work
out of the box; remote endpoints without a key raise ``NotConfiguredError``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urlparse

import httpx

from sakkath.config import Settings, resolve_secret
from sakkath.errors import LLMError, LLMUnavailableError, NotConfiguredError
from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.llm.base import ChatMessage, LLMProvider, LLMResponse, ToolCall
from sakkath.logging_setup import get_logger

log = get_logger("llm")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_RETRY_STATUS = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3
_BACKOFF_BASE_S = 0.8


class OpenAICompatProvider(LLMProvider):
    name = "openai_compat"

    def __init__(self, settings: Settings, bus: EventBus | None = None) -> None:
        self.settings = settings.llm
        self.bus = bus
        self._client: httpx.AsyncClient | None = None
        self._api_key: str | None = None

    # ------------------------------------------------------------------ life
    async def start(self) -> None:
        host = urlparse(self.settings.base_url).hostname or ""
        key = resolve_secret(self.settings.api_key_env)
        if not key and host not in _LOCAL_HOSTS:
            raise NotConfiguredError(
                f"LLM access requires ${self.settings.api_key_env} "
                f"(base_url={self.settings.base_url}). "
                "Set it in your environment, or point llm.base_url at a local "
                "OpenAI-compatible server such as Ollama."
            )
        self._api_key = key
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._client = httpx.AsyncClient(
            base_url=self.settings.base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(self.settings.timeout_s, connect=10.0),
        )
        log.info("llm provider ready", extra={
            "base_url": self.settings.base_url, "model": self.settings.model,
            "key": "set" if key else "none(local)",
        })

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ------------------------------------------------------------------ chat
    async def chat(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        if self._client is None:
            raise LLMUnavailableError("LLM provider was not started (call start())")

        payload: dict[str, Any] = {
            "model": self.settings.model,
            "messages": [m.to_api() for m in messages],
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        try:
            response = await self._post_with_retry(payload)
        except httpx.TimeoutException as exc:
            raise LLMUnavailableError(
                f"LLM request timed out after {self.settings.timeout_s:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError(f"LLM endpoint unreachable: {exc}") from exc

        if response.status_code in {401, 403}:
            raise LLMError("LLM credentials rejected — check the API key")
        if response.status_code == 404:
            raise LLMError(f"model '{self.settings.model}' not found at "
                           f"{self.settings.base_url}")
        if response.status_code == 429:
            detail = _error_message(response)
            raise LLMUnavailableError(
                f"LLM rate limited or out of quota (429){detail}")
        if response.status_code >= 500:
            raise LLMUnavailableError(f"LLM server error ({response.status_code})")
        if response.status_code >= 400:
            raise LLMError(f"LLM request failed ({response.status_code}): "
                           f"{response.text[:400]}")

        try:
            body = response.json()
            choice = body["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"unexpected LLM response shape: {exc}") from exc

        tool_calls: list[ToolCall] = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") or {}
            raw_args = function.get("arguments") or "{}"
            try:
                arguments = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                if not isinstance(arguments, dict):
                    arguments = {"_": arguments}
            except (json.JSONDecodeError, TypeError, ValueError):
                arguments = {}
                log.warning("tool call had invalid JSON arguments",
                            extra={"tool": function.get("name")})
            tool_calls.append(ToolCall(
                id=str(raw.get("id") or f"call_{len(tool_calls)}"),
                name=str(function.get("name") or ""),
                arguments=arguments,
                extra=raw.get("extra_content") or None,
            ))

        return LLMResponse(
            text=_content_text(message),
            tool_calls=tool_calls,
            finish_reason=str(choice.get("finish_reason") or "stop"),
            usage=body.get("usage") or {},
            model=str(body.get("model") or self.settings.model),
        )

    async def _post_with_retry(self, payload: dict[str, Any]) -> httpx.Response:
        """POST with backoff on transient provider errors (429/5xx)."""
        assert self._client is not None
        delay = _BACKOFF_BASE_S
        last: httpx.Response | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            last = await self._client.post("/chat/completions", json=payload)
            if last.status_code not in _RETRY_STATUS or attempt == _MAX_ATTEMPTS:
                return last
            retry_after = last.headers.get("retry-after")
            try:
                wait = float(retry_after) if retry_after else delay
            except ValueError:
                wait = delay
            wait = min(max(wait, 0.0), 10.0)
            log.warning("llm transient error — retrying", extra={
                "status": last.status_code, "attempt": attempt, "wait_s": round(wait, 2)})
            await asyncio.sleep(wait)
            delay *= 2
        assert last is not None
        return last

    async def list_models(self, base_url: str | None = None) -> dict[str, Any]:
        """Discover model ids from an OpenAI-compatible ``/models`` endpoint."""
        url = (base_url or self.settings.base_url).strip().rstrip("/")
        if not url:
            return {"ok": False, "models": [], "error": "base_url is empty"}
        key = self._api_key or resolve_secret(self.settings.api_key_env)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        reuse = self._client is not None and not base_url
        client = self._client
        temp: httpx.AsyncClient | None = None
        if not reuse:
            temp = httpx.AsyncClient(
                base_url=url, headers=headers,
                timeout=httpx.Timeout(20.0, connect=8.0),
            )
            client = temp
        try:
            response = await client.get("/models")
        except httpx.HTTPError as exc:
            return {"ok": False, "models": [], "base_url": url,
                    "error": f"endpoint unreachable: {exc}"}
        finally:
            if temp is not None:
                await temp.aclose()
        if response.status_code in {401, 403}:
            return {"ok": False, "models": [], "base_url": url,
                    "error": "credentials rejected - check the API key"}
        if response.status_code >= 400:
            return {"ok": False, "models": [], "base_url": url,
                    "error": f"/models returned {response.status_code}"}
        try:
            body = response.json()
        except ValueError:
            return {"ok": False, "models": [], "base_url": url,
                    "error": "endpoint did not return JSON"}
        raw = body.get("data") if isinstance(body, dict) else body
        if not isinstance(raw, list):
            return {"ok": False, "models": [], "base_url": url,
                    "error": "unexpected /models response shape"}
        models = sorted({
            str(item.get("id")).strip()
            for item in raw
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        })
        return {"ok": True, "models": models, "base_url": url,
                "current": self.settings.model, "count": len(models)}

    def describe(self) -> dict[str, Any]:
        return {"provider": self.name, "base_url": self.settings.base_url,
                "model": self.settings.model}


def _content_text(message: dict[str, Any]) -> str:
    """Normalize provider message content (string, parts list, or reasoning)."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
                elif isinstance(text, dict) and isinstance(text.get("value"), str):
                    parts.append(text["value"])
        if parts:
            return "".join(parts)
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _error_message(response: httpx.Response) -> str:
    """Best-effort extraction of a provider error message for user-facing text."""
    try:
        body = response.json()
        msg = None
        if isinstance(body, dict):
            msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else None
            msg = msg or body.get("message")
        if msg:
            return f": {str(msg)[:300]}"
    except Exception:  # noqa: BLE001 - body may not be JSON
        pass
    return ""


def build_provider(settings: Settings, bus: EventBus | None = None) -> LLMProvider:
    if settings.llm.provider == "openai_compat":
        return OpenAICompatProvider(settings, bus)
    raise NotConfiguredError(f"unknown llm.provider: {settings.llm.provider}")
