"""WebSocket + static-file server.

One TCP port serves both:
  * ``/`` … static frontend files (Three.js app),
  * ``/ws`` … the JSON protocol connection.

Responsibilities
  * client registry, per-connection auth handshake,
  * inbound command dispatch → event bus,
  * outbound broadcast of selected bus topics to all connected clients,
  * graceful shutdown (drain + close frames).

The server knows nothing about voice/tools/memory — it only shuttles messages.
"""

from __future__ import annotations

import asyncio
import mimetypes
import secrets
import urllib.parse
from pathlib import Path
from typing import Any

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from sakkath.config import Settings
from sakkath.errors import AuthenticationError, PermissionDeniedError, ProtocolError
from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.logging_setup import get_logger
from sakkath.transport import protocol
from sakkath.transport.protocol import Message

log = get_logger("transport")

# Bus topics forwarded to clients (transport internals and raw requests excluded).
BROADCAST_TOPICS: tuple[str, ...] = (
    "assistant.*",
    "tool.*",
    "voice.*",
    "audio.*",
    "gesture.*",
    "hand.*",
    "camera.*",
    "ui.*",
    "screen.*",
    "update.*",
    "chat.response",
    "memory.*",
    "reminder.*",
    "system.error",
    Topics.CLIENT_LOG,
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".wasm": "application/wasm",
    ".map": "application/json",
    ".glsl": "text/plain; charset=utf-8",
}


class Client:
    """One connected frontend/device."""

    __slots__ = ("conn", "id", "authed", "audio_subscribed", "name")

    def __init__(self, conn: ServerConnection, client_id: str) -> None:
        self.conn = conn
        self.id = client_id
        self.authed = False
        self.audio_subscribed = False
        self.name = "unnamed"

    async def send(self, message: Message) -> None:
        try:
            await self.conn.send(message.to_json())
        except Exception as exc:  # noqa: BLE001 - connection may drop mid-send
            log.debug("send failed", extra={"client": self.id, "error": str(exc)})


class WSServer:
    """Owns the listening socket, clients, and bus bridging."""

    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self.settings = settings
        self.bus = bus
        self.clients: dict[str, Client] = {}
        self.token: str | None = None
        self._server: Any = None
        self._subs: list[str] = []
        self._frontend_root = Path(settings.server.frontend_dir).resolve()
        self.assistant_state: str = "IDLE"
        self.runtime_info: dict[str, Any] = {}

    # ------------------------------------------------------------------ life
    async def start(self) -> None:
        from sakkath.config import resolve_secret

        self.token = resolve_secret(self.settings.security.api_token_env)
        loopback = self.settings.server.host in {"127.0.0.1", "localhost", "::1"}
        if not self.token and not (loopback and self.settings.security.allow_unauthenticated_localhost):
            raise AuthenticationError(
                f"Set ${self.settings.security.api_token_env} to start a non-local server."
            )

        for pattern in BROADCAST_TOPICS:
            self._subs.append(self.bus.subscribe(pattern, self._on_bus_event, source="ws_server"))

        self._server = await serve(
            self._connection_handler,
            self.settings.server.host,
            self.settings.server.port,
            process_request=self._process_request,
            ping_interval=20,
            ping_timeout=20,
            max_size=protocol.MAX_MESSAGE_BYTES,
            compression=None,
        )
        log.info(
            "websocket server listening",
            extra={"host": self.settings.server.host, "port": self.settings.server.port,
                   "frontend": str(self._frontend_root) if self.settings.server.serve_frontend else None},
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:  # pragma: no cover
                pass
            self._server = None
        for client in list(self.clients.values()):
            try:
                await client.conn.close(1001, "server shutting down")
            except Exception:  # pragma: no cover
                pass
        self.clients.clear()
        for sub_id in self._subs:
            self.bus.unsubscribe(sub_id)
        self._subs.clear()
        log.info("websocket server stopped")

    # ----------------------------------------------------------- http (static)
    async def _process_request(self, connection: ServerConnection,
                               request: Request) -> Response | None:
        parsed = urllib.parse.urlparse(request.path)
        if parsed.path == "/ws":
            if not self._origin_allowed(request):
                log.warning("rejected websocket origin",
                            extra={"origin": request.headers.get("Origin", "")})
                return _response(403, "forbidden")
            # Pre-authorise via ?token= so browsers don't need a manual auth step.
            supplied = urllib.parse.parse_qs(parsed.query).get("token", [None])[0]
            if self.token and supplied and secrets.compare_digest(str(supplied), self.token):
                connection._sakkath_preauth = True  # type: ignore[attr-defined]
            return None  # proceed with the WebSocket handshake
        if not self.settings.server.serve_frontend:
            return _response(404, "not found")
        if request.method not in {"GET", "HEAD"}:
            return _response(405, "method not allowed")
        path = parsed.path
        if path in {"/", "/index.html"}:
            path = "/index.html"
        return await self._serve_static(path, head=request.method == "HEAD")

    def _origin_allowed(self, request: Request) -> bool:
        """Reject cross-site browser WebSockets; allow same-origin and non-browser clients."""
        origin = (request.headers.get("Origin") or "").strip().rstrip("/")
        if not origin:
            return True
        configured = {item.strip().rstrip("/") for item in self.settings.security.allowed_origins}
        if origin in configured:
            return True
        host = (request.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        parsed = urllib.parse.urlsplit(origin)
        return parsed.scheme in {"http", "https"} and parsed.netloc.lower() == host

    async def _serve_static(self, url_path: str, *, head: bool = False) -> Response:
        root = self._frontend_root
        candidate = (root / url_path.lstrip("/")).resolve()
        try:
            candidate.relative_to(root)  # path traversal guard
        except ValueError:
            return _response(403, "forbidden")

        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            return _response(404, "not found")

        ctype = _CONTENT_TYPES.get(candidate.suffix) \
            or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        try:
            size = candidate.stat().st_size
            body = b"" if head else await asyncio.to_thread(candidate.read_bytes)
        except OSError:
            return _response(500, "Internal Server Error", "read error")
        headers = Headers()
        headers["Content-Type"] = ctype
        headers["Content-Length"] = str(size)
        headers["Cache-Control"] = "no-cache"
        return Response(200, "OK", headers, body)

    # -------------------------------------------------------------- websocket
    async def _connection_handler(self, conn: ServerConnection) -> None:
        client_id = f"c{len(self.clients):03d}{secrets.token_hex(2)}"
        client = Client(conn, client_id)

        if self.token is None or getattr(conn, "_sakkath_preauth", False):
            client.authed = True

        if self.clients.__len__() >= self.settings.server.max_clients:
            await conn.close(1013, "too many clients")
            return

        self.clients[client_id] = client
        await client.send(protocol.hello({
            "server": "sakkath",
            "protocol_version": 1,
            "client_id": client_id,
            "authed": client.authed or self.token is None,
            "token_required": self.token is not None,
            "capabilities": [
                "chat", "tools", "audio", "hand", "voice", "panels",
                "reminders", "desktop", "settings", "auth", "memory", "updates",
            ],
        }))
        await client.send(protocol.event("system.snapshot", self.snapshot()))
        await self.bus.publish(Topics.CLIENT_CONNECTED, {"client_id": client_id}, source="ws_server")
        log.info("client connected", extra={"client": client_id, "authed": client.authed})

        auth_task: asyncio.Task[None] | None = None
        if not client.authed:
            auth_task = asyncio.create_task(
                self._enforce_auth_timeout(client, self.settings.server.auth_timeout_s),
                name=f"auth-timeout-{client_id}",
            )
        try:
            async for raw in conn:
                try:
                    message = protocol.decode(raw)
                except ProtocolError as exc:
                    await client.send(protocol.error_message("0", exc.code, exc.message))
                    continue

                if not client.authed and message.type in {"command", "ping"}:
                    if message.type == "ping":
                        await client.send(Message(type="pong", id=message.id))
                        continue
                    if not await self._try_auth(client, message):
                        continue
                    if message.topic == "auth":
                        continue

                await self._dispatch(client, message)
        except Exception as exc:  # noqa: BLE001
            if "1001" not in str(type(exc).__name__):
                log.debug("connection ended", extra={"client": client_id, "error": str(exc)})
        finally:
            if auth_task is not None:
                auth_task.cancel()
            self.clients.pop(client_id, None)
            await self.bus.publish(Topics.CLIENT_DISCONNECTED, {"client": client_id},
                                   source="ws_server")
            log.info("client disconnected", extra={"client": client_id})

    async def _enforce_auth_timeout(self, client: Client, timeout: float) -> None:
        try:
            await asyncio.sleep(timeout)
        except asyncio.CancelledError:
            return
        if client.authed:
            return
        log.warning("authentication timeout", extra={"client": client.id})
        try:
            await client.conn.close(1008, "authentication timeout")
        except Exception:  # noqa: BLE001 - connection already gone
            pass

    # ------------------------------------------------------------------ auth
    async def _try_auth(self, client: Client, message: Message) -> bool:
        if message.type != "command" or message.topic != "auth":
            await client.send(protocol.error_message(
                message.id, "auth_error", "send {type:'command', topic:'auth'} first"))
            return False
        supplied = str(message.data.get("token", ""))
        if self.token is None or secrets.compare_digest(supplied, self.token):
            client.authed = True
            await client.send(protocol.result(message.id, "auth", {"ok": True}))
            log.info("client authenticated", extra={"client": client.id})
            return True
        await client.send(protocol.error_message(message.id, "auth_error", "invalid token"))
        log.warning("auth failed", extra={"client": client.id})
        return False

    # -------------------------------------------------------------- dispatch
    async def _dispatch(self, client: Client, message: Message) -> None:
        if message.type == "ping":
            await client.send(Message(type="pong", id=message.id))
            return
        if message.type != "command":
            return

        handler = _COMMANDS.get(message.topic)
        if handler is None:
            await client.send(protocol.error_message(
                message.id, "unknown_command", f"unknown command: {message.topic}"))
            return
        try:
            data = await handler(self, client, message)
            await client.send(protocol.result(message.id, message.topic, data or {}))
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", "command_failed")
            await client.send(protocol.error_message(
                message.id, str(code), str(getattr(exc, "message", exc))))
            log.warning("command failed",
                        extra={"client": client.id, "command": message.topic, "error": str(exc)})

    async def _on_bus_event(self, event: Any) -> None:
        if event.topic == Topics.ASSISTANT_STATE:
            self.assistant_state = str(event.data.get("state", self.assistant_state))
        elif event.topic == Topics.VOICE_STATE:
            self.runtime_info["voice"] = dict(event.data)
        elif event.topic == Topics.CAMERA_STATE:
            self.runtime_info["vision"] = dict(event.data)
        message = protocol.event(event.topic, event.data, event.correlation_id)
        # unauthenticated clients never receive bus traffic
        targets = [c for c in self.clients.values() if c.authed or self.token is None]
        if event.topic == Topics.AUDIO_FRAME:
            targets = [c for c in targets if c.audio_subscribed]
        if not targets:
            return
        await asyncio.gather(*(c.send(message) for c in targets),
                             return_exceptions=True)

    # ---------------------------------------------------------------- helpers
    def snapshot(self) -> dict[str, Any]:
        data = dict(self.runtime_info)
        data["assistant_state"] = self.assistant_state
        registry = getattr(self, "tool_registry", None)
        if registry is not None:
            data["tools"] = registry.summary()
        return data

    async def broadcast_event(self, topic: str, data: dict[str, Any]) -> None:
        message = protocol.event(topic, data)
        targets = [c for c in self.clients.values() if c.authed or self.token is None]
        await asyncio.gather(*(c.send(message) for c in targets),
                             return_exceptions=True)

    def connected(self) -> list[Client]:
        return list(self.clients.values())


def _response(status: int, reason: str, body: str = "",
              content_type: str = "text/plain; charset=utf-8") -> Response:
    payload = body.encode()
    headers = Headers()
    headers["Content-Type"] = content_type
    headers["Content-Length"] = str(len(payload))
    headers["Cache-Control"] = "no-cache"
    return Response(status, reason, headers, payload)


# --------------------------------------------------------------------------- #
# Command handlers (topic → coroutine(server, client, message) -> dict|None)
# --------------------------------------------------------------------------- #
def _bool_field(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ProtocolError(f"{key} must be a boolean")
    return value


async def _cmd_auth(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    # The first auth is handled by _try_auth() before dispatch (it sends the
    # result itself). Reaching this handler means the client is already
    # authenticated, so just acknowledge without sending a second result.
    if not client.authed:
        raise AuthenticationError("not authenticated")
    return {"ok": True}


async def _cmd_chat_submit(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    text = str(message.data.get("text", "")).strip()
    if not text:
        raise ProtocolError("text is required")
    source = str(message.data.get("source", "text"))
    # Fire-and-forget: a turn can take many seconds and may await a tool
    # confirmation the user sends back over this same connection. Awaiting the
    # publish here would block this connection's read loop and deadlock.
    server.bus.publish_soon(
        Topics.CHAT_REQUEST,
        {"text": text, "source": source, "client_id": client.id},
        source="websocket", correlation_id=message.id,
    )
    return {"accepted": True, "correlation_id": message.id}


async def _cmd_tool_confirm(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    call_id = str(message.data.get("call_id", ""))
    approved = message.data.get("approved", False)
    if not call_id:
        raise ProtocolError("call_id is required")
    if not isinstance(approved, bool):
        # bool("false") is True; never let a truthy string approve a tool.
        raise ProtocolError("approved must be a boolean")
    await server.bus.publish(
        Topics.TOOL_CONFIRMED,
        {"call_id": call_id, "approved": approved, "decided_by": client.id},
        source="websocket",
    )
    return {"call_id": call_id, "approved": approved}


async def _cmd_audio_subscribe(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    client.audio_subscribed = _bool_field(message.data, "on", True)
    return {"on": client.audio_subscribed}


async def _cmd_ui_cursor(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    await server.bus.publish(
        Topics.UI_CURSOR,
        {"x": float(message.data.get("x", 0.0)), "y": float(message.data.get("y", 0.0)),
         "client_id": client.id},
        source="websocket",
    )
    return None


async def _cmd_subscribe_state(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    """Client asks for a snapshot of current state after connecting."""
    return server.snapshot()


async def _cmd_tool_invoke(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    """Frontend helper: run a READ-ONLY tool directly (HUD telemetry).

    Anything above READ must go through the assistant (LLM → validation →
    confirmation), so this path can never be used to launch apps or capture
    the screen.
    """
    executor = getattr(server, "tool_executor", None)
    if executor is None:
        raise ProtocolError("tool executor not available")
    name = str(message.data.get("name", ""))
    args = message.data.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ProtocolError("args must be an object")
    from sakkath.tools.executor import ACTOR_SYSTEM
    from sakkath.tools.types import PermissionLevel

    spec = executor.registry.get(name)
    if spec.permission > PermissionLevel.READ:
        raise PermissionDeniedError(
            f"'{name}' is not READ-only; ask SAKKATH instead of invoking it directly")
    result = await executor.execute(name, args, initiated_by=ACTOR_SYSTEM,
                                    correlation_id=message.id)
    return result.to_dict()


async def _cmd_tools_list(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    registry = getattr(server, "tool_registry", None)
    if registry is None:
        return {"tools": []}
    return {"tools": registry.summary()}


async def _cmd_models_list(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    provider = getattr(_app(server), "llm", None)
    lister = getattr(provider, "list_models", None)
    if not callable(lister):
        return {"ok": False, "models": [],
                "error": "the active LLM provider does not support model discovery"}
    base_url = str(message.data.get("base_url", "") or "").strip() or None
    try:
        return await lister(base_url)
    except Exception as exc:  # noqa: BLE001 - surfaced to the settings UI
        return {"ok": False, "models": [], "error": str(exc)}


async def _cmd_voice_toggle(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    # Non-blocking: enabling the pipeline loads the STT model and opens the
    # mic (seconds), which must not stall the connection or the request
    # would time out on the client. State arrives via `voice.state` events.
    server.bus.publish_soon(
        Topics.VOICE_TOGGLE,
        {"on": _bool_field(message.data, "on", True), "requested_by": client.id},
        source="websocket",
    )
    return {"accepted": True}


async def _cmd_vision_toggle(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    # Non-blocking for the same reason as the voice toggle (camera/model start).
    server.bus.publish_soon(
        Topics.VISION_TOGGLE,
        {"on": _bool_field(message.data, "on", True), "requested_by": client.id},
        source="websocket",
    )
    return {"accepted": True}


def _reminders(server: WSServer):
    manager = getattr(server, "reminders", None)
    if manager is None:
        raise ProtocolError("reminders are not available")
    return manager


async def _cmd_reminders_list(server: WSServer, client: Client,
                              message: Message) -> dict[str, Any]:
    manager = _reminders(server)
    status = str(message.data.get("status", "pending") or "pending")
    if status not in {"pending", "done", "cancelled", "all"}:
        raise ProtocolError("status must be pending, done, cancelled or all")
    try:
        limit = int(message.data.get("limit", 50))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("limit must be an integer") from exc
    reminders = await manager.list(status, limit=limit)
    return {"reminders": [item.to_dict() for item in reminders]}


async def _cmd_reminder_create(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    manager = _reminders(server)
    text = str(message.data.get("text", "")).strip()
    if not text:
        raise ProtocolError("text is required")
    try:
        reminder = await manager.create(
            text,
            when=str(message.data.get("when", "") or "") or None,
            due_ts=(
                float(message.data["due_ts"])
                if message.data.get("due_ts") is not None else None
            ),
            repeat=str(message.data.get("repeat", "") or "") or None,
            interval_s=(
                int(float(message.data["interval_minutes"]) * 60)
                if message.data.get("interval_minutes") is not None else None
            ),
            time_of_day=str(message.data.get("time_of_day", "") or "") or None,
            source=f"ui:{client.id}",
        )
    except (ValueError, TypeError) as exc:
        raise ProtocolError(str(exc)) from exc
    return {"reminder": reminder.to_dict()}


async def _cmd_reminder_cancel(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    manager = _reminders(server)
    reminder_id = str(message.data.get("id", "")).strip()
    if not reminder_id:
        raise ProtocolError("id is required")
    if not await manager.cancel(reminder_id):
        raise ProtocolError(f"no pending reminder with id {reminder_id!r}")
    return {"id": reminder_id, "cancelled": True}


async def _cmd_reminder_complete(server: WSServer, client: Client,
                                 message: Message) -> dict[str, Any]:
    manager = _reminders(server)
    reminder_id = str(message.data.get("id", "")).strip()
    if not reminder_id:
        raise ProtocolError("id is required")
    if not await manager.complete(reminder_id):
        raise ProtocolError(f"no pending reminder with id {reminder_id!r}")
    return {"id": reminder_id, "completed": True}


async def _cmd_reminder_snooze(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    manager = _reminders(server)
    reminder_id = str(message.data.get("id", "")).strip()
    if not reminder_id:
        raise ProtocolError("id is required")
    try:
        minutes = int(message.data.get("minutes", 5))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("minutes must be an integer") from exc
    reminder = await manager.snooze(reminder_id, minutes)
    if reminder is None:
        raise ProtocolError(f"no pending reminder with id {reminder_id!r}")
    return {"reminder": reminder.to_dict()}


async def _cmd_shutdown(server: WSServer, client: Client, message: Message) -> dict[str, Any]:
    if not server.settings.security.allow_remote_shutdown:
        raise PermissionDeniedError("remote shutdown is disabled")
    log.warning("shutdown requested via websocket", extra={"client": client.id})
    await server.bus.publish(Topics.SYSTEM_SHUTDOWN, {"reason": "websocket command",
                                                      "client": client.id}, source="ws_server")
    return {"ok": True}


def _app(server: WSServer):
    app = getattr(server, "app", None)
    if app is None:
        raise ProtocolError("application services are not available")
    return app


async def _cmd_assistant_stop(server: WSServer, client: Client,
                              message: Message) -> dict[str, Any]:
    await server.bus.publish(
        Topics.ASSISTANT_STOP,
        {"source": f"websocket:{client.id}"},
        source="websocket",
    )
    return {"stopped": True}


async def _cmd_screen_ask_area(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    app = _app(server)
    if not app.overlay.available:
        raise ProtocolError(
            app.overlay.unavailable_reason or "area selection is unavailable")
    mode = str(message.data.get("mode", "") or "")
    if mode and mode not in {"rectangle", "freehand"}:
        raise ProtocolError("mode must be rectangle or freehand")
    server.bus.publish_soon(
        Topics.SCREEN_ASK_AREA,
        {"source": f"websocket:{client.id}", **({"mode": mode} if mode else {})},
        source="websocket",
    )
    return {"accepted": True}


async def _cmd_ui_toggle_visible(server: WSServer, client: Client,
                                 message: Message) -> dict[str, Any]:
    data = {"source": f"websocket:{client.id}"}
    force = str(message.data.get("force", "") or "").lower()
    if force in {"show", "hide"}:
        data["force"] = force
    elif "visible" in message.data:
        data["visible"] = _bool_field(message.data, "visible", True)
    await server.bus.publish(Topics.UI_TOGGLE_VISIBLE, data, source="websocket")
    return {"accepted": True}


async def _cmd_ui_companion(server: WSServer, client: Client,
                            message: Message) -> dict[str, Any]:
    app = _app(server)
    action = str(message.data.get("action", "configure")).lower()
    if action not in {"configure", "toggle"}:
        raise ProtocolError("action must be configure or toggle")
    payload: dict[str, Any] = {"action": action, "source": f"websocket:{client.id}"}
    for key in ("enabled", "character", "size", "offset_px"):
        if key in message.data:
            payload[key] = message.data[key]
    await server.bus.publish(Topics.UI_COMPANION, payload, source="websocket")
    return {**app._companion, "overlay_available": app.overlay.available}


async def _cmd_ui_annotate(server: WSServer, client: Client,
                           message: Message) -> dict[str, Any]:
    app = _app(server)
    shapes = message.data.get("shapes")
    if not isinstance(shapes, list) or not shapes:
        raise ProtocolError("shapes must be a non-empty array")
    if len(shapes) > 64:
        raise ProtocolError("too many shapes")
    if not app.overlay.available:
        raise ProtocolError("desktop overlay is unavailable")
    payload = {"shapes": shapes}
    if "ttl_s" in message.data:
        payload["ttl_s"] = message.data["ttl_s"]
    await server.bus.publish(Topics.UI_ANNOTATE, payload, source="websocket")
    return {"accepted": True, "drawn": len(shapes)}


async def _cmd_settings_get(server: WSServer, client: Client,
                            message: Message) -> dict[str, Any]:
    return _app(server).settings_snapshot()


async def _cmd_settings_update(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    changes = message.data.get("changes")
    if not isinstance(changes, dict):
        raise ProtocolError("changes must be an object")
    try:
        return _app(server).apply_settings(changes)
    except ValueError as exc:
        raise ProtocolError(str(exc)) from exc


async def _cmd_capture_set(server: WSServer, client: Client,
                           message: Message) -> dict[str, Any]:
    app = _app(server)
    enabled = _bool_field(message.data, "enabled", True)
    app.settings.ui.exclude_from_capture = enabled
    enabled = app.capture.set_enabled(enabled)
    if enabled:
        from sakkath.desktop.capture import apply_exclusion
        apply_exclusion(("SAKKATH",), True)
    return {"enabled": enabled}


async def _cmd_autostart_get(server: WSServer, client: Client,
                             message: Message) -> dict[str, Any]:
    from sakkath.system import autostart
    return {"enabled": autostart.is_enabled(),
            "command": autostart.command_preview()}


async def _cmd_autostart_set(server: WSServer, client: Client,
                             message: Message) -> dict[str, Any]:
    from sakkath.system import autostart
    enabled = _bool_field(message.data, "enabled", True)
    result = await asyncio.to_thread(autostart.set_enabled, enabled)
    if result.get("ok"):
        _app(server).settings.ui.launch_at_login = bool(result.get("enabled"))
    return result


async def _cmd_update_check(server: WSServer, client: Client,
                            message: Message) -> dict[str, Any]:
    from sakkath.system import updates
    result = await asyncio.to_thread(
        updates.check, _bool_field(message.data, "fetch", True))
    await server.bus.publish(
        Topics.UPDATE_STATUS, {"action": "checked", **result}, source="websocket")
    return result


async def _cmd_update_apply(server: WSServer, client: Client,
                            message: Message) -> dict[str, Any]:
    from sakkath.system import updates
    result = await asyncio.to_thread(updates.apply_update)
    await server.bus.publish(
        Topics.UPDATE_STATUS, {"action": "applied", **result}, source="websocket")
    return result


async def _cmd_auth_status(server: WSServer, client: Client,
                           message: Message) -> dict[str, Any]:
    return await asyncio.to_thread(_app(server).auth.status)


async def _cmd_auth_set_key(server: WSServer, client: Client,
                            message: Message) -> dict[str, Any]:
    provider = str(message.data.get("provider", "")).strip()
    api_key = str(message.data.get("api_key", "")).strip()
    if not provider or not api_key:
        raise ProtocolError("provider and api_key are required")
    return await asyncio.to_thread(
        _app(server).auth.set_api_key, provider, api_key)


async def _cmd_auth_delete_key(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    provider = str(message.data.get("provider", "")).strip()
    if not provider:
        raise ProtocolError("provider is required")
    return await asyncio.to_thread(_app(server).auth.delete_api_key, provider)


async def _cmd_auth_oauth_start(server: WSServer, client: Client,
                                message: Message) -> dict[str, Any]:
    return await _app(server).auth.start_device_flow()


async def _cmd_auth_oauth_poll(server: WSServer, client: Client,
                               message: Message) -> dict[str, Any]:
    return await _app(server).auth.poll_device_flow()


async def _cmd_memory_list(server: WSServer, client: Client,
                           message: Message) -> dict[str, Any]:
    app = _app(server)
    try:
        limit = max(1, min(int(message.data.get("limit", 40)), 100))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("limit must be an integer") from exc
    messages = await app.memory.store.recent_messages(limit)
    facts = await app.memory.store.list_facts(limit)
    preferences = await app.memory.store.get_preferences()
    stats = await app.memory.store.stats()
    return {
        "messages": [
            {"id": item.id, "role": item.role, "content": item.content,
             "ts": item.ts, "session_id": item.session_id}
            for item in messages
        ],
        "facts": [
            {"id": item.id, "content": item.content, "tags": item.tags,
             "ts": item.ts, "source": item.source}
            for item in facts
        ],
        "preferences": preferences,
        "stats": stats,
    }


async def _cmd_memory_search(server: WSServer, client: Client,
                             message: Message) -> dict[str, Any]:
    app = _app(server)
    query = str(message.data.get("query", "")).strip()
    if not query:
        raise ProtocolError("query is required")
    try:
        limit = max(1, min(int(message.data.get("limit", 20)), 50))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("limit must be an integer") from exc
    results = await app.memory.search(query, limit)
    return {"query": query, "results": [
        {"kind": item.kind, "content": item.content, "ts": item.ts,
         "score": item.score, "id": item.id, "session_id": item.session_id}
        for item in results
    ]}


async def _cmd_memory_delete(server: WSServer, client: Client,
                             message: Message) -> dict[str, Any]:
    app = _app(server)
    kind = str(message.data.get("kind", "")).strip().lower()
    if kind == "message":
        ident = str(message.data.get("id", "")).strip()
        if not ident:
            raise ProtocolError("id is required")
        return {"deleted": await app.memory.forget_message(ident)}
    if kind == "fact":
        ident = str(message.data.get("id", "")).strip()
        if not ident:
            raise ProtocolError("id is required")
        return {"deleted": await app.memory.forget_fact(ident)}
    if kind == "preference":
        key = str(message.data.get("key", "")).strip()
        if not key:
            raise ProtocolError("key is required")
        return {"deleted": await app.memory.forget_preference(key)}
    if kind == "conversation":
        session_id = str(message.data.get("session_id", "default")).strip()
        return {"deleted": await app.memory.forget_conversation(session_id)}
    raise ProtocolError("kind must be message, fact, preference or conversation")


_COMMANDS = {
    "auth": _cmd_auth,
    "chat.submit": _cmd_chat_submit,
    "tool.confirm": _cmd_tool_confirm,
    "tool.invoke": _cmd_tool_invoke,
    "tools.list": _cmd_tools_list,
    "models.list": _cmd_models_list,
    "voice.toggle": _cmd_voice_toggle,
    "vision.toggle": _cmd_vision_toggle,
    "audio.subscribe": _cmd_audio_subscribe,
    "ui.cursor": _cmd_ui_cursor,
    "state.get": _cmd_subscribe_state,
    "reminders.list": _cmd_reminders_list,
    "reminder.create": _cmd_reminder_create,
    "reminder.cancel": _cmd_reminder_cancel,
    "reminder.complete": _cmd_reminder_complete,
    "reminder.snooze": _cmd_reminder_snooze,
    "assistant.stop": _cmd_assistant_stop,
    "screen.ask_area": _cmd_screen_ask_area,
    "ui.toggle_visible": _cmd_ui_toggle_visible,
    "ui.companion": _cmd_ui_companion,
    "ui.annotate": _cmd_ui_annotate,
    "settings.get": _cmd_settings_get,
    "settings.update": _cmd_settings_update,
    "capture.set": _cmd_capture_set,
    "autostart.get": _cmd_autostart_get,
    "autostart.set": _cmd_autostart_set,
    "update.check": _cmd_update_check,
    "update.apply": _cmd_update_apply,
    "auth.status": _cmd_auth_status,
    "auth.set_key": _cmd_auth_set_key,
    "auth.delete_key": _cmd_auth_delete_key,
    "auth.oauth.start": _cmd_auth_oauth_start,
    "auth.oauth.poll": _cmd_auth_oauth_poll,
    "memory.list": _cmd_memory_list,
    "memory.search": _cmd_memory_search,
    "memory.delete": _cmd_memory_delete,
    "shutdown": _cmd_shutdown,
}
