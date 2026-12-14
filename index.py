"""Limited FastAPI entrypoint for Vercel.

The full SAKKATH assistant is a long-running desktop agent (raw WebSocket
transport, microphone, camera, screen capture, OS automation) and cannot run on
Vercel. This module exposes only the stateless HTTP surface that does work in a
serverless function: health, non-secret config, and a chat proxy to the
configured OpenAI-compatible LLM.

Secrets are read from environment variables only (never bundled or hardcoded).
"""

from __future__ import annotations

import os

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="SAKKATH", version="0.1.0")

DEFAULT_BASE_URL = "https://ai.hackclub.com/proxy/v1"
DEFAULT_MODEL = "google/gemma-4-31b-it:free"


def _llm_settings() -> tuple[str, str, str, str | None]:
    base_url = os.environ.get("SAKKATH_LLM__BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    model = os.environ.get("SAKKATH_LLM__MODEL", DEFAULT_MODEL)
    key_env = os.environ.get("SAKKATH_LLM__API_KEY_ENV", "HACKCLUB_API_KEY")
    return base_url, model, key_env, os.environ.get(key_env)


@app.get("/api")
def api_root() -> dict:
    return {
        "service": "sakkath",
        "version": "0.1.0",
        "endpoints": ["/api/health", "/api/config", "/api/chat"],
    }


@app.get("/api/health")
def health() -> dict:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "ok": True,
        "service": "sakkath",
        "version": "0.1.0",
        "llm": {
            "configured": bool(api_key),
            "model": model,
            "base_url": base_url,
            "key_env": key_env,
        },
    }


@app.get("/api/config")
def config() -> dict:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "llm": {
            "provider": "openai_compat",
            "base_url": base_url,
            "model": model,
            "api_key_env": key_env,
            "configured": bool(api_key),
        },
        "transport": "http",
        "note": "Desktop-only features are unavailable in this deployment.",
    }


class ChatRequest(BaseModel):
    message: str
    model: str | None = None


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict:
    base_url, model, key_env, api_key = _llm_settings()
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail=f"LLM not configured: set {key_env}",
        )
    payload = {
        "model": req.model or model,
        "messages": [{"role": "user", "content": req.message}],
        "max_tokens": int(os.environ.get("SAKKATH_LLM__MAX_TOKENS", "1024")),
        "temperature": float(os.environ.get("SAKKATH_LLM__TEMPERATURE", "0.4")),
    }
    timeout = float(os.environ.get("SAKKATH_LLM__TIMEOUT_S", "60"))
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
    except httpx.HTTPError as exc:  # pragma: no cover - network dependent
        raise HTTPException(status_code=502, detail=f"upstream request failed: {exc}")
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail="upstream LLM returned an error")
    data = resp.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):  # pragma: no cover - defensive
        content = ""
    return {"message": content, "model": payload["model"]}
