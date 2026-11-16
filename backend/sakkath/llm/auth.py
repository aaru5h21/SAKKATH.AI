"""Provider credential profiles and a generic OAuth device-flow helper."""

from __future__ import annotations

import time
from typing import Any

from sakkath.config import Settings, forget_cached_secret, resolve_secret
from sakkath.errors import NotConfiguredError
from sakkath.logging_setup import get_logger

log = get_logger("llm.auth")

SERVICE = "sakkath"

PROVIDERS: tuple[dict[str, str], ...] = (
    {"id": "hackclub", "name": "Hack Club AI", "env": "HACKCLUB_API_KEY"},
    {"id": "openai", "name": "OpenAI", "env": "OPENAI_API_KEY"},
    {"id": "anthropic", "name": "Anthropic", "env": "ANTHROPIC_API_KEY"},
    {"id": "gemini", "name": "Google Gemini", "env": "GEMINI_API_KEY"},
    {"id": "openrouter", "name": "OpenRouter", "env": "OPENROUTER_API_KEY"},
    {"id": "nvidia", "name": "NVIDIA NIM", "env": "API_KEY_NVIDIA"},
    {"id": "fish_audio", "name": "Fish Audio", "env": "FISH_AUDIO_API_KEY"},
)


def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


class ProviderAuth:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._device: dict[str, Any] | None = None

    def status(self) -> dict[str, Any]:
        ring = _keyring()
        providers = []
        for provider in PROVIDERS:
            env = provider["env"]
            providers.append({
                **provider,
                "configured": bool(resolve_secret(env)),
                "env_configured": bool(_env(env)),
                "stored_in_keyring": bool(_stored(env)) if ring else False,
            })
        return {
            "providers": providers,
            "keyring_available": ring is not None,
            "oauth": {
                "enabled": bool(self.settings.llm.oauth_enabled),
                "configured": bool(
                    self.settings.llm.oauth_client_id
                    and self.settings.llm.oauth_device_authorization_url
                    and self.settings.llm.oauth_token_url
                ),
                "provider": self.settings.llm.oauth_provider_name,
            },
            "active": {
                "base_url": self.settings.llm.base_url,
                "model": self.settings.llm.model,
                "api_key_env": self.settings.llm.api_key_env,
                "key_configured": bool(resolve_secret(self.settings.llm.api_key_env)),
            },
        }

    def set_api_key(self, provider: str, api_key: str) -> dict[str, Any]:
        entry = _provider(provider)
        key = str(api_key or "").strip()
        if not key:
            raise NotConfiguredError("api key is empty")
        ring = _keyring()
        if ring is None:
            return {
                "ok": False,
                "error": "keyring is not installed; set the environment variable directly",
                "env": entry["env"],
            }
        try:
            ring.set_password(SERVICE, entry["env"], key)
            forget_cached_secret(entry["env"])
        except Exception as exc:
            return {"ok": False, "error": f"could not store key: {exc}"}
        log.info("provider api key stored", extra={"provider": entry["id"]})
        return {"ok": True, "provider": entry["id"], "env": entry["env"]}

    def delete_api_key(self, provider: str) -> dict[str, Any]:
        entry = _provider(provider)
        ring = _keyring()
        if ring is None:
            return {"ok": False, "error": "keyring is not installed"}
        try:
            ring.delete_password(SERVICE, entry["env"])
        except Exception:
            pass
        forget_cached_secret(entry["env"])
        return {"ok": True, "provider": entry["id"]}

    async def start_device_flow(self) -> dict[str, Any]:
        cfg = self.settings.llm
        if not cfg.oauth_enabled:
            raise NotConfiguredError("llm.oauth_enabled is false")
        if not (cfg.oauth_client_id and cfg.oauth_device_authorization_url
                and cfg.oauth_token_url):
            raise NotConfiguredError(
                "configure llm.oauth_client_id, oauth_device_authorization_url "
                "and oauth_token_url first")
        import httpx

        data = {"client_id": cfg.oauth_client_id}
        if cfg.oauth_scope:
            data["scope"] = cfg.oauth_scope
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            response = await client.post(cfg.oauth_device_authorization_url, data=data)
        if response.status_code >= 400:
            raise NotConfiguredError(
                f"device authorization failed ({response.status_code}): "
                f"{response.text[:300]}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise NotConfiguredError("device authorization returned non-JSON") from exc
        self._device = {
            "device_code": str(payload.get("device_code", "")),
            "user_code": str(payload.get("user_code", "")),
            "verification_uri": str(
                payload.get("verification_uri")
                or payload.get("verification_url") or ""),
            "verification_uri_complete": str(
                payload.get("verification_uri_complete") or ""),
            "expires_at": time.time() + float(payload.get("expires_in", 600)),
            "interval": max(2.0, float(payload.get("interval", 5))),
            "client_id": cfg.oauth_client_id,
        }
        return {key: value for key, value in self._device.items()
                if key not in {"device_code", "client_id"}}

    async def poll_device_flow(self) -> dict[str, Any]:
        cfg = self.settings.llm
        device = self._device
        if device is None:
            raise NotConfiguredError("no device flow in progress")
        if time.time() > float(device["expires_at"]):
            self._device = None
            return {"status": "expired"}
        import httpx

        data = {
            "client_id": device["client_id"],
            "device_code": device["device_code"],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            response = await client.post(cfg.oauth_token_url, data=data)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code < 400 and payload.get("access_token"):
            self._device = None
            return self._store_token(str(payload["access_token"]))
        error = str(payload.get("error", ""))
        if error in {"authorization_pending", "slow_down"}:
            return {"status": "pending", "error": error,
                    "interval": device["interval"]}
        self._device = None
        return {"status": "failed",
                "error": str(payload.get("error_description") or error
                             or f"HTTP {response.status_code}")[:300]}

    def _store_token(self, token: str) -> dict[str, Any]:
        env = self.settings.llm.oauth_token_env
        ring = _keyring()
        if ring is None:
            return {"status": "authorized", "stored": False,
                    "error": "keyring unavailable; token not persisted"}
        try:
            ring.set_password(SERVICE, env, token)
        except Exception as exc:
            return {"status": "authorized", "stored": False,
                    "error": f"could not store token: {exc}"}
        return {"status": "authorized", "stored": True, "env": env}


def _provider(provider: str) -> dict[str, str]:
    wanted = str(provider or "").strip().lower()
    for entry in PROVIDERS:
        if entry["id"] == wanted:
            return entry
    raise NotConfiguredError(f"unknown provider profile: {provider!r}")


def _env(name: str) -> str | None:
    import os
    value = os.environ.get(name, "").strip()
    return value or None


def _stored(name: str) -> str | None:
    ring = _keyring()
    if ring is None:
        return None
    try:
        return ring.get_password(SERVICE, name)
    except Exception:
        return None
