"""SAKKATH web demo: FastAPI entrypoint for Vercel.

Speaks the same WebSocket protocol as the desktop app on ``/ws`` so the
existing Three.js HUD works unchanged. Only safe, stateless features are
available: chat, reminders, memory, settings and read-only telemetry. All
desktop capabilities (shell, files, input, screen, apps, mic, camera) are
disabled by design.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import secrets
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing, suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from dotenv import load_dotenv

    _ROOT = Path(__file__).resolve().parent.parent
    load_dotenv(_ROOT / ".env")
    load_dotenv(_ROOT / "backend" / ".env")
except Exception:
    pass


APP_VERSION = "0.1.0"
PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 256 * 1024
DEFAULT_BASE_URL = "https://ai.hackclub.com/proxy/v1"
DEFAULT_MODEL = "google/gemma-4-31b-it"
DEFAULT_FALLBACK_MODELS = "qwen/qwen3-32b,google/gemini-2.5-flash-lite"

SYSTEM_PROMPT = (
    "You are SAKKATH AI, a concise, friendly assistant running as the web demo "
    "of a desktop assistant. You cannot access the user's computer: no files, "
    "shell or commands, mouse, keyboard, screen, camera, microphone, installed "
    "apps, or operating-system actions. Never claim to have performed such "
    "actions. If asked, explain those features are available in the SAKKATH "
    "desktop app. You can chat, answer questions, explain code, brainstorm, and "
    "help with reminders. Keep replies short, usually under 120 words, unless "
    "the user asks for detail."
)

_VALID_TYPES = {"event", "command", "result", "error", "hello", "ping", "pong"}
_COMMAND_TYPES = {"command", "ping", "pong", "event"}


class DemoError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _db_path() -> Path:
    explicit = os.environ.get("SAKKATH_DB_PATH")
    if explicit:
        return Path(explicit)
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path("/tmp/sakkath-demo.db")
    return Path(tempfile.gettempdir()) / "sakkath-demo.db"


_DB_PATH = _db_path()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    due_ts REAL,
    repeat TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_ts REAL NOT NULL,
    source TEXT
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_ts);
"""


def _connect() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> None:
    with closing(_connect()) as conn:
        conn.executescript(_SCHEMA)
        conn.commit()


try:
    _init_db()
except Exception:
    pass


def _clean_setting(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().lstrip("\ufeff")
    if not value:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        return None
    return value


def _llm_settings() -> tuple[str, str, str, str | None]:
    base_url = _clean_setting(
        os.environ.get("SAKKATH_LLM__BASE_URL", DEFAULT_BASE_URL)
    ) or DEFAULT_BASE_URL
    model = _clean_setting(os.environ.get("SAKKATH_LLM__MODEL")) or DEFAULT_MODEL
    if model.endswith(":free"):
        model = model[:-5]
    key_env = _clean_setting(os.environ.get("SAKKATH_LLM__API_KEY_ENV")) or "HACKCLUB_API_KEY"
    api_key = _clean_setting(os.environ.get(key_env))
    return base_url.rstrip("/"), model, key_env, api_key


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}{secrets.token_hex(4)}"


def _frame(frame_type: str, topic: str = "", data: dict[str, Any] | None = None,
           msg_id: str | None = None) -> dict[str, Any]:
    return {
        "v": PROTOCOL_VERSION,
        "type": frame_type,
        "id": msg_id or uuid.uuid4().hex,
        "topic": topic,
        "ts": _now(),
        "data": data or {},
    }


def _decode(raw: str) -> dict[str, Any]:
    if len(raw) > MAX_MESSAGE_BYTES:
        raise DemoError("protocol_error", "message too large")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DemoError("protocol_error", f"invalid JSON: {exc.msg}") from exc
    if not isinstance(obj, dict):
        raise DemoError("protocol_error", "frame must be a JSON object")
    frame_type = obj.get("type")
    if frame_type not in _VALID_TYPES:
        raise DemoError("protocol_error", f"unknown frame type: {frame_type!r}")
    version = obj.get("v", PROTOCOL_VERSION)
    if not isinstance(version, int) or version > PROTOCOL_VERSION:
        raise DemoError("protocol_error", f"unsupported protocol version: {version}")
    topic = obj.get("topic", "")
    if not isinstance(topic, str):
        raise DemoError("protocol_error", "topic must be a string")
    data = obj.get("data")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise DemoError("protocol_error", "data must be an object")
    return {
        "type": frame_type,
        "topic": topic,
        "data": data,
        "id": str(obj.get("id") or uuid.uuid4().hex),
    }


def _snapshot() -> dict[str, Any]:
    return {
        "version": APP_VERSION,
        "mode": "demo",
        "assistant_state": "IDLE",
        "tools": [],
        "voice": {
            "available": False,
            "state": "unavailable",
            "reason": "voice runs in the desktop app",
        },
        "vision": {
            "available": False,
            "state": "unavailable",
            "reason": "camera runs in the desktop app",
        },
        "desktop": {"available": False},
    }


def _settings_snapshot() -> dict[str, Any]:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "settings": {
            "llm": {"base_url": base_url, "model": model, "api_key_env": key_env},
            "voice": {"enabled": False},
            "vision": {"enabled": False},
            "ui": {"briefing": {"quiet_hours": "22:00-07:00"}},
            "server": {"host": "0.0.0.0", "port": 443},
            "security": {"allow_unauthenticated_localhost": False},
            "memory": {"enabled": True},
            "reminders": {"enabled": True},
            "logging": {"level": "INFO"},
        },
        "desktop": {
            "overlay": False,
            "uia": False,
            "hotkeys": False,
            "tray": False,
            "capture_exclusion": False,
        },
        "autostart": {"enabled": False, "command": ""},
        "updates": {"available": False},
        "demo": {"enabled": True, "key_configured": bool(api_key)},
    }


def _auth_status() -> dict[str, Any]:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "providers": [
            {
                "id": "hackclub",
                "name": "Hack Club AI",
                "env": "HACKCLUB_API_KEY",
                "configured": bool(api_key),
                "env_configured": bool(api_key),
                "stored_in_keyring": False,
            }
        ],
        "keyring_available": False,
        "oauth": {"enabled": False, "configured": False},
        "active": {
            "base_url": base_url,
            "model": model,
            "api_key_env": key_env,
            "key_configured": bool(api_key),
        },
    }


# --------------------------------------------------------------------------- #
# SQLite helpers (run in a worker thread to keep the event loop responsive)
# --------------------------------------------------------------------------- #
def _store_message(session_id: str, role: str, content: str) -> None:
    with closing(_connect()) as conn:
        conn.execute(
            "INSERT INTO messages(session_id, role, content, ts) VALUES(?,?,?,?)",
            (session_id, role, content, _now()),
        )
        conn.execute(
            "DELETE FROM messages WHERE session_id=? AND id NOT IN "
            "(SELECT id FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 200)",
            (session_id, session_id),
        )
        conn.commit()


def _load_history(session_id: str, limit: int = 12) -> list[dict[str, str]]:
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]


def _reminder_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"],
        "due_ts": row["due_ts"],
        "repeat": row["repeat"],
        "status": row["status"],
        "created_ts": row["created_ts"],
        "source": row["source"],
    }


def _list_reminders(status: str, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    with closing(_connect()) as conn:
        if status == "all":
            rows = conn.execute(
                "SELECT * FROM reminders ORDER BY COALESCE(due_ts, 9e18) ASC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status=? "
                "ORDER BY COALESCE(due_ts, 9e18) ASC LIMIT ?",
                (status, limit),
            ).fetchall()
    return [_reminder_dict(row) for row in rows]


def _parse_when(value: str) -> float | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    match = re.fullmatch(
        r"in\s+(\d+(?:\.\d+)?)\s*(second|sec|secs|minute|min|mins|hour|hr|hrs|day|days)s?",
        text,
    )
    if match:
        amount = float(match.group(1))
        unit = match.group(2)
        factor = 1
        if unit.startswith("min"):
            factor = 60
        elif unit.startswith("h"):
            factor = 3600
        elif unit.startswith("d"):
            factor = 86400
        return _now() + amount * factor
    match = re.fullmatch(r"(tomorrow)\s*(?:at\s*)?(\d{1,2}):(\d{2})?", text)
    if match:
        base = datetime.now() + timedelta(days=1)
        hour = int(match.group(2))
        minute = int(match.group(3) or 0)
        return base.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()
    match = re.fullmatch(r"(?:today\s+)?(?:at\s+)?(\d{1,2}):(\d{2})", text)
    if match:
        base = datetime.now()
        hour = int(match.group(1))
        minute = int(match.group(2))
        target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= _now():
            target += timedelta(days=1)
        return target.timestamp()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _create_reminder(text: str, due_ts: float | None, repeat: str | None,
                     source: str) -> dict[str, Any]:
    reminder_id = _new_id("r")
    created = _now()
    due = due_ts if due_ts is not None else created + 600
    with closing(_connect()) as conn:
        conn.execute(
            "INSERT INTO reminders(id, text, due_ts, repeat, status, created_ts, source) "
            "VALUES(?,?,?,?,?,?,?)",
            (reminder_id, text, due, repeat or "none", "pending", created, source),
        )
        row = conn.execute("SELECT * FROM reminders WHERE id=?", (reminder_id,)).fetchone()
        conn.commit()
    return _reminder_dict(row)


def _set_reminder_status(reminder_id: str, status: str) -> bool:
    with closing(_connect()) as conn:
        cur = conn.execute(
            "UPDATE reminders SET status=? WHERE id=? AND status='pending'",
            (status, reminder_id),
        )
        conn.commit()
        return cur.rowcount > 0


def _snooze_reminder(reminder_id: str, minutes: int) -> dict[str, Any] | None:
    due = _now() + max(1, minutes) * 60
    with closing(_connect()) as conn:
        cur = conn.execute(
            "UPDATE reminders SET due_ts=?, status='pending' "
            "WHERE id=? AND status='pending'",
            (due, reminder_id),
        )
        row = conn.execute("SELECT * FROM reminders WHERE id=?", (reminder_id,)).fetchone()
        conn.commit()
    if cur.rowcount <= 0 or row is None:
        return None
    return _reminder_dict(row)


def _fire_due() -> list[tuple[dict[str, Any], float | None]]:
    now = _now()
    fired: list[tuple[dict[str, Any], float | None]] = []
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE status='pending' AND due_ts IS NOT NULL "
            "AND due_ts <= ?",
            (now,),
        ).fetchall()
        for row in rows:
            repeat = str(row["repeat"] or "none").lower()
            step = {"hourly": 3600, "daily": 86400, "weekly": 604800}.get(repeat)
            item = _reminder_dict(row)
            if step:
                next_due = float(row["due_ts"]) + step
                while next_due <= now:
                    next_due += step
                conn.execute("UPDATE reminders SET due_ts=? WHERE id=?",
                             (next_due, row["id"]))
                item["due_ts"] = next_due
                fired.append((item, next_due))
            else:
                conn.execute("UPDATE reminders SET status='done' WHERE id=?",
                             (row["id"],))
                item["status"] = "done"
                fired.append((item, None))
        conn.commit()
    return fired


def _memory_list(limit: int = 100) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    with closing(_connect()) as conn:
        messages = conn.execute(
            "SELECT id, session_id, role, content, ts FROM messages "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        reminders = conn.execute(
            "SELECT * FROM reminders ORDER BY created_ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return {
        "messages": [dict(row) for row in messages],
        "reminders": [_reminder_dict(row) for row in reminders],
        "facts": [],
        "preferences": {},
        "conversations": [],
    }


def _memory_search(query: str, limit: int = 20) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 50))
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT id, session_id, content, ts FROM messages "
            "WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
    return [
        {
            "kind": "message",
            "id": row["id"],
            "session_id": row["session_id"],
            "content": row["content"],
            "ts": row["ts"],
            "score": 1.0,
        }
        for row in rows
    ]


def _memory_delete(kind: str, data: dict[str, Any]) -> bool:
    with closing(_connect()) as conn:
        if kind == "conversation":
            session_id = str(data.get("session_id", "web"))
            cur = conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
        elif kind == "message":
            cur = conn.execute("DELETE FROM messages WHERE id=?",
                               (str(data.get("id", "")),))
        else:
            return False
        conn.commit()
        return cur.rowcount > 0


# --------------------------------------------------------------------------- #
# LLM
# --------------------------------------------------------------------------- #
def _model_candidates(primary: str) -> list[str]:
    raw = os.environ.get("SAKKATH_LLM__FALLBACK_MODELS", DEFAULT_FALLBACK_MODELS)
    candidates: list[str] = []
    for name in [primary, *raw.split(",")]:
        name = name.strip()
        if name.endswith(":free"):
            name = name[:-5]
        if name and name not in candidates:
            candidates.append(name)
    return candidates


def _llm_failure(exc: BaseException) -> str:
    name = type(exc).__name__
    if "protocol" in name.lower():
        return "invalid LLM request (check API key formatting)"
    return name


async def _complete_chat(session_id: str, text: str) -> str:
    base_url, model, key_env, api_key = _llm_settings()
    await asyncio.to_thread(_store_message, session_id, "user", text)

    if not api_key:
        reply = (
            "The SAKKATH web demo is online, but no LLM key is configured on the "
            f"server. Set {key_env} to enable chat. Desktop tools (files, shell, "
            "screen, mouse, keyboard, apps, mic, camera) stay disabled here."
        )
        await asyncio.to_thread(_store_message, session_id, "assistant", reply)
        return reply

    history = await asyncio.to_thread(_load_history, session_id, 12)
    payload = {
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history],
        "max_tokens": int(os.environ.get("SAKKATH_LLM__MAX_TOKENS", "900")),
        "temperature": float(os.environ.get("SAKKATH_LLM__TEMPERATURE", "0.5")),
    }
    timeout = float(os.environ.get("SAKKATH_LLM__TIMEOUT_S", "30"))
    retry_statuses = {400, 408, 409, 425, 429, 500, 502, 503, 504}
    candidates = _model_candidates(model)
    reply = ""
    last_error = "no response"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for index, candidate in enumerate(candidates):
                payload["model"] = candidate
                try:
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json=payload,
                    )
                except Exception as exc:
                    last_error = _llm_failure(exc)
                    continue
                if resp.status_code >= 400:
                    last_error = f"HTTP {resp.status_code}"
                    if resp.status_code in retry_statuses and index + 1 < len(candidates):
                        continue
                    break
                try:
                    data = resp.json()
                    content = data["choices"][0]["message"].get("content") or ""
                except (ValueError, KeyError, IndexError, TypeError):
                    last_error = "unexpected response"
                    continue
                content = content.strip()
                if content:
                    reply = content
                    break
                last_error = "empty response"
    except Exception as exc:
        last_error = _llm_failure(exc)

    if not reply:
        reply = (
            f"I couldn't get a response from the model right now ({last_error}). "
            "Please try again in a moment."
        )

    await asyncio.to_thread(_store_message, session_id, "assistant", reply)
    return reply


async def _list_models(base_url_override: str | None = None) -> dict[str, Any]:
    base_url, model, key_env, api_key = _llm_settings()
    if base_url_override:
        base_url = base_url_override.rstrip("/")
    if not api_key:
        return {"ok": False, "models": [], "error": f"LLM not configured: set {key_env}"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
        if resp.status_code >= 400:
            return {"ok": False, "models": [], "error": f"HTTP {resp.status_code}"}
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else None
        models = [
            item.get("id")
            for item in items
            if isinstance(item, dict) and item.get("id")
        ] if isinstance(items, list) else []
        return {"ok": True, "models": models, "current": model}
    except Exception as exc:
        return {"ok": False, "models": [], "error": str(exc)}


# --------------------------------------------------------------------------- #
# WebSocket session
# --------------------------------------------------------------------------- #
class Session:
    def __init__(self, ws: WebSocket, client_id: str, authed: bool,
                 token_required: bool) -> None:
        self.ws = ws
        self.id = client_id
        self.session_id = "web"
        self.authed = authed
        self.token_required = token_required
        self.closed = False
        self.queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
        self.current: asyncio.Task[None] | None = None

    async def send(self, frame_type: str, topic: str = "",
                   data: dict[str, Any] | None = None,
                   msg_id: str | None = None) -> None:
        if self.closed:
            return
        try:
            await self.ws.send_text(json.dumps(
                _frame(frame_type, topic, data, msg_id),
                ensure_ascii=False, separators=(",", ":"),
            ))
        except Exception:
            self.closed = True

    async def event(self, topic: str, data: dict[str, Any]) -> None:
        await self.send("event", topic, data)

    async def emit_fired(self) -> None:
        fired = await asyncio.to_thread(_fire_due)
        for reminder, next_due in fired:
            await self.event("reminder.fired", {
                "reminder": reminder,
                "next_due_ts": next_due,
            })

    async def worker(self) -> None:
        while not self.closed:
            item = await self.queue.get()
            if item is None:
                return
            text, correlation_id = item
            self.current = asyncio.create_task(self._respond(text, correlation_id))
            try:
                await self.current
            except asyncio.CancelledError:
                pass
            finally:
                self.current = None

    async def _respond(self, text: str, correlation_id: str) -> None:
        await self.event("assistant.state", {"state": "THINKING"})
        try:
            reply = await _complete_chat(self.session_id, text)
            if self.closed:
                return
            await self.event("assistant.transcript", {
                "role": "assistant", "text": reply, "source": "chat",
            })
            await self.event("chat.response", {
                "text": reply, "correlation_id": correlation_id, "stopped": False,
            })
            await self.event("assistant.state", {"state": "IDLE"})
        except asyncio.CancelledError:
            if not self.closed:
                with suppress(Exception):
                    await self.event("chat.response", {
                        "text": "Stopped.", "correlation_id": correlation_id, "stopped": True,
                    })
                with suppress(Exception):
                    await self.event("assistant.state", {"state": "IDLE"})
        except Exception as exc:
            if not self.closed:
                msg = _llm_failure(exc)
                with suppress(Exception):
                    await self.event("assistant.transcript", {
                        "role": "assistant", "text": f"Error: {msg}", "source": "chat",
                    })
                with suppress(Exception):
                    await self.event("chat.response", {
                        "text": f"Error: {msg}", "correlation_id": correlation_id, "stopped": False,
                    })
                with suppress(Exception):
                    await self.event("assistant.state", {"state": "IDLE"})

    async def ticker(self) -> None:
        while not self.closed:
            await asyncio.sleep(30)
            if self.closed:
                return
            try:
                await self.emit_fired()
            except Exception:
                pass


async def _handle_command(session: Session, message: dict[str, Any]) -> dict[str, Any]:
    topic = message["topic"]
    data = message["data"]

    if topic == "auth":
        return {"ok": True}
    if topic == "chat.submit":
        text = str(data.get("text", "")).strip()
        if not text:
            raise DemoError("protocol_error", "text is required")
        session.queue.put_nowait((text, message["id"]))
        return {"accepted": True, "correlation_id": message["id"]}
    if topic == "assistant.stop":
        while not session.queue.empty():
            with suppress(asyncio.QueueEmpty):
                session.queue.get_nowait()
        if session.current and not session.current.done():
            session.current.cancel()
        return {"stopped": True}
    if topic == "state.get":
        await session.emit_fired()
        return _snapshot()
    if topic == "audio.subscribe":
        return {"on": False, "available": False}
    if topic in {"voice.toggle", "vision.toggle"}:
        feature = "Microphone" if topic == "voice.toggle" else "Camera"
        raise DemoError("unavailable", f"{feature} is only available in the desktop app")
    if topic == "screen.ask_area":
        raise DemoError("unavailable", "Screen capture is only available in the desktop app")
    if topic == "tool.invoke":
        name = str(data.get("name", ""))
        if name == "get_system_information":
            return {
                "ok": True,
                "tool": name,
                "data": {
                    "demo": True,
                    "deployment": "vercel" if os.environ.get("VERCEL") else "local",
                    "platform": platform.system() or os.name,
                    "python": platform.python_version(),
                },
            }
        raise DemoError(
            "permission_denied",
            f"'{name}' is not available in the web demo; only READ-only telemetry is allowed",
        )
    if topic == "tools.list":
        return {"tools": []}
    if topic == "models.list":
        return await _list_models(str(data.get("base_url", "") or "") or None)
    if topic == "settings.get":
        return _settings_snapshot()
    if topic == "settings.update":
        changes = data.get("changes")
        if not isinstance(changes, dict):
            raise DemoError("protocol_error", "changes must be an object")
        return {"ok": True, "restart_required": [], "applied": list(changes)}
    if topic == "auth.status":
        return _auth_status()
    if topic == "auth.set_key":
        return {
            "ok": False,
            "error": "The web demo reads keys from server environment variables; "
                     "set HACKCLUB_API_KEY in the deployment settings.",
        }
    if topic == "auth.delete_key":
        return {"ok": False, "error": "Keys are managed by the server environment."}
    if topic in {"auth.oauth.start", "auth.oauth.poll"}:
        raise DemoError("unavailable", "OAuth device flow is only available in the desktop app")
    if topic == "reminders.list":
        status = str(data.get("status", "pending") or "pending")
        if status not in {"pending", "done", "cancelled", "all"}:
            raise DemoError("protocol_error", "status must be pending, done, cancelled or all")
        await session.emit_fired()
        reminders = await asyncio.to_thread(
            _list_reminders, status, int(data.get("limit", 50) or 50))
        return {"reminders": reminders}
    if topic == "reminder.create":
        text = str(data.get("text", "")).strip()
        if not text:
            raise DemoError("protocol_error", "text is required")
        due_ts = data.get("due_ts")
        if due_ts is not None:
            try:
                due_ts = float(due_ts)
            except (TypeError, ValueError) as exc:
                raise DemoError("protocol_error", "due_ts must be a number") from exc
        else:
            due_ts = _parse_when(str(data.get("when", "") or ""))
        repeat = str(data.get("repeat", "") or "none")
        reminder = await asyncio.to_thread(
            _create_reminder, text, due_ts, repeat, f"ui:{session.id}")
        return {"reminder": reminder}
    if topic in {"reminder.cancel", "reminder.complete"}:
        reminder_id = str(data.get("id", "")).strip()
        if not reminder_id:
            raise DemoError("protocol_error", "id is required")
        cancelled = topic == "reminder.cancel"
        status = "cancelled" if cancelled else "done"
        if not await asyncio.to_thread(_set_reminder_status, reminder_id, status):
            raise DemoError("protocol_error", f"no pending reminder with id {reminder_id!r}")
        return {"id": reminder_id, "cancelled" if cancelled else "completed": True}
    if topic == "reminder.snooze":
        reminder_id = str(data.get("id", "")).strip()
        if not reminder_id:
            raise DemoError("protocol_error", "id is required")
        try:
            minutes = int(data.get("minutes", 5))
        except (TypeError, ValueError) as exc:
            raise DemoError("protocol_error", "minutes must be an integer") from exc
        reminder = await asyncio.to_thread(_snooze_reminder, reminder_id, minutes)
        if reminder is None:
            raise DemoError("protocol_error", f"no pending reminder with id {reminder_id!r}")
        return {"reminder": reminder}
    if topic == "tool.confirm":
        return {
            "call_id": str(data.get("call_id", "")),
            "approved": bool(data.get("approved", False)),
        }
    if topic == "memory.list":
        try:
            limit = int(data.get("limit", 100))
        except (TypeError, ValueError) as exc:
            raise DemoError("protocol_error", "limit must be an integer") from exc
        return await asyncio.to_thread(_memory_list, limit)
    if topic == "memory.search":
        query = str(data.get("query", "")).strip()
        if not query:
            raise DemoError("protocol_error", "query is required")
        try:
            limit = int(data.get("limit", 20))
        except (TypeError, ValueError) as exc:
            raise DemoError("protocol_error", "limit must be an integer") from exc
        results = await asyncio.to_thread(_memory_search, query, limit)
        return {"query": query, "results": results}
    if topic == "memory.delete":
        kind = str(data.get("kind", "")).strip().lower()
        if kind not in {"message", "conversation"}:
            raise DemoError("protocol_error", "kind must be message or conversation")
        return {"deleted": await asyncio.to_thread(_memory_delete, kind, data)}
    if topic == "capture.set":
        return {"enabled": False}
    if topic == "autostart.get":
        return {"enabled": False, "command": ""}
    if topic == "autostart.set":
        return {"ok": False, "enabled": False, "error": "not available in the web demo"}
    if topic == "update.check":
        return {"available": False, "update_available": False}
    if topic == "update.apply":
        return {"ok": False, "error": "not available in the web demo"}
    if topic == "ui.toggle_visible":
        return {"accepted": True}
    if topic == "ui.annotate":
        raise DemoError("unavailable", "Desktop overlay is only available in the desktop app")
    if topic == "ui.cursor":
        return {}
    if topic == "shutdown":
        raise DemoError("permission_denied", "remote shutdown is disabled")

    raise DemoError("unknown_topic", f"unknown command: {topic!r}")


app = FastAPI(title="SAKKATH", version=APP_VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api")
def api_root() -> dict[str, Any]:
    return {
        "service": "sakkath",
        "version": APP_VERSION,
        "mode": "demo",
        "endpoints": ["/api/health", "/api/config", "/api/chat", "/ws"],
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "ok": True,
        "service": "sakkath",
        "version": APP_VERSION,
        "mode": "demo",
        "llm": {
            "configured": bool(api_key),
            "model": model,
            "base_url": base_url,
            "key_env": key_env,
        },
    }


@app.get("/api/config")
def config() -> dict[str, Any]:
    base_url, model, key_env, api_key = _llm_settings()
    return {
        "llm": {
            "provider": "openai_compat",
            "base_url": base_url,
            "model": model,
            "api_key_env": key_env,
            "configured": bool(api_key),
        },
        "transport": "websocket",
        "mode": "demo",
        "disabled": [
            "shell", "files", "mouse", "keyboard", "screen",
            "apps", "microphone", "camera",
        ],
    }


class ChatRequest(BaseModel):
    message: str
    model: str | None = None


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict[str, Any]:
    _, _, key_env, api_key = _llm_settings()
    if not api_key:
        raise HTTPException(status_code=503, detail=f"LLM not configured: set {key_env}")
    reply = await _complete_chat("api", req.message)
    return {"message": reply}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    token = ws.query_params.get("token", "")
    required = os.environ.get("SAKKATH_TOKEN", "")
    authed = not required or secrets.compare_digest(token, required)
    client_id = _new_id("c")
    await ws.accept()
    session = Session(ws, client_id, authed, bool(required))

    await session.send("hello", "hello", {
        "server": "sakkath",
        "version": APP_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "client_id": client_id,
        "authed": authed,
        "token_required": bool(required),
        "mode": "demo",
        "capabilities": ["chat", "reminders", "memory", "settings", "auth"],
    })
    await session.event("system.snapshot", _snapshot())

    worker = asyncio.create_task(session.worker())
    ticker = asyncio.create_task(session.ticker())
    try:
        while True:
            try:
                raw = await ws.receive_text()
            except RuntimeError:
                break
            try:
                message = _decode(raw)
            except DemoError as exc:
                await session.send("error", "error",
                                   {"code": exc.code, "message": exc.message}, "0")
                continue

            if message["type"] == "ping":
                await session.send("pong", "", {}, message["id"])
                continue
            if message["type"] != "command":
                continue

            if not session.authed:
                if message["topic"] != "auth":
                    await session.send("error", "error", {
                        "code": "auth_error",
                        "message": "send {type:'command', topic:'auth'} first",
                    }, message["id"])
                    continue
                provided = str(message["data"].get("token", ""))
                if required and secrets.compare_digest(provided, required):
                    session.authed = True
                    await session.send("result", "auth", {"ok": True}, message["id"])
                else:
                    await session.send("error", "error", {
                        "code": "auth_error", "message": "invalid token",
                    }, message["id"])
                continue

            try:
                result = await _handle_command(session, message)
            except DemoError as exc:
                if not session.closed:
                    await session.send("error", "error", {
                        "code": exc.code, "message": exc.message,
                    }, message["id"])
                continue
            except Exception as exc:
                if not session.closed:
                    await session.send("error", "error", {
                        "code": "internal_error", "message": str(exc),
                    }, message["id"])
                continue

            if not session.closed:
                await session.send("result", message["topic"], result, message["id"])
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        session.closed = True
        with suppress(Exception):
            session.queue.put_nowait(None)
        if session.current and not session.current.done():
            session.current.cancel()
        worker.cancel()
        ticker.cancel()
        with suppress(BaseException):
            await worker
        with suppress(BaseException):
            await ticker
        with suppress(Exception):
            await ws.close()


_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "web.main:app",
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8000")),
        reload=False,
    )
