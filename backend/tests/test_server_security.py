"""Transport security and runtime snapshot regression tests."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from websockets.datastructures import Headers
from websockets.http11 import Request

from sakkath.errors import PermissionDeniedError, ProtocolError
from sakkath.events.types import Topics
from sakkath.transport import protocol
from sakkath.transport.server import (
    Client,
    WSServer,
    _cmd_audio_subscribe,
    _cmd_shutdown,
    _cmd_tool_invoke,
)


def _request(origin: str | None = None, host: str = "127.0.0.1:8765") -> Request:
    headers = Headers()
    headers["Host"] = host
    if origin is not None:
        headers["Origin"] = origin
    return Request("/ws", headers)


def test_origin_policy_allows_non_browser_and_same_origin(settings, bus):
    server = WSServer(settings, bus)
    assert server._origin_allowed(_request())
    assert server._origin_allowed(_request("http://127.0.0.1:8765"))
    assert server._origin_allowed(_request("https://127.0.0.1:8765"))


def test_origin_policy_rejects_cross_site(settings, bus):
    server = WSServer(settings, bus)
    assert not server._origin_allowed(_request("http://evil.example"))
    assert not server._origin_allowed(_request("null"))


def test_origin_policy_honours_explicit_allowlist(settings, bus):
    settings.security.allowed_origins = ["https://hud.example/"]
    server = WSServer(settings, bus)
    assert server._origin_allowed(_request("https://hud.example"))
    assert server._origin_allowed(_request("https://hud.example/"))


async def test_auth_timeout_closes_unauthenticated_client(settings, bus):
    class _Conn:
        def __init__(self) -> None:
            self.closed: tuple[int, str] | None = None

        async def close(self, code: int, reason: str) -> None:
            self.closed = (code, reason)

    conn = _Conn()
    client = Client(conn, "c1")  # type: ignore[arg-type]
    server = WSServer(settings, bus)

    await server._enforce_auth_timeout(client, 0.01)

    assert conn.closed == (1008, "authentication timeout")


async def test_auth_timeout_leaves_authenticated_client_open(settings, bus):
    class _Conn:
        def __init__(self) -> None:
            self.closed = False

        async def close(self, code: int, reason: str) -> None:
            self.closed = True

    conn = _Conn()
    client = Client(conn, "c1")  # type: ignore[arg-type]
    client.authed = True
    server = WSServer(settings, bus)

    await server._enforce_auth_timeout(client, 0.01)

    assert conn.closed is False


async def test_shutdown_is_disabled_by_default(settings, bus):
    server = WSServer(settings, bus)
    with pytest.raises(PermissionDeniedError):
        await _cmd_shutdown(server, SimpleNamespace(id="c1"),  # type: ignore[arg-type]
                            protocol.command("shutdown"))


async def test_shutdown_can_be_enabled(settings, bus):
    settings.security.allow_remote_shutdown = True
    server = WSServer(settings, bus)
    seen: list[dict] = []
    bus.subscribe(Topics.SYSTEM_SHUTDOWN, lambda event: seen.append(event.data))

    result = await _cmd_shutdown(server, SimpleNamespace(id="c1"),  # type: ignore[arg-type]
                                 protocol.command("shutdown"))

    assert result == {"ok": True}
    assert seen and seen[0]["client"] == "c1"


async def test_strict_boolean_fields(settings, bus):
    server = WSServer(settings, bus)
    client = SimpleNamespace(id="c1", audio_subscribed=False)

    assert await _cmd_audio_subscribe(
        server, client, protocol.command("audio.subscribe", {"on": False})) == {"on": False}
    assert client.audio_subscribed is False
    with pytest.raises(ProtocolError):
        await _cmd_audio_subscribe(
            server, client, protocol.command("audio.subscribe", {"on": "false"}))


def test_snapshot_includes_runtime_and_tools(settings, bus):
    server = WSServer(settings, bus)
    server.assistant_state = "THINKING"
    server.runtime_info = {"voice": {"available": True}, "port": 8765}
    server.tool_registry = SimpleNamespace(summary=lambda: [{"name": "read"}])  # type: ignore[attr-defined]

    snap = server.snapshot()

    assert snap["assistant_state"] == "THINKING"
    assert snap["voice"] == {"available": True}
    assert snap["tools"] == [{"name": "read"}]


async def test_tool_invoke_rejects_non_object_args(settings, bus):
    server = WSServer(settings, bus)
    server.tool_executor = SimpleNamespace()  # type: ignore[attr-defined]
    client = SimpleNamespace(id="c1")

    for bad in ([], 0, "", 1.5, ["a"]):
        with pytest.raises(ProtocolError):
            await _cmd_tool_invoke(
                server, client, protocol.command("tool.invoke", {"name": "x", "args": bad}))

    # omitted / null args are allowed (means "no arguments")
    with pytest.raises(Exception) as excinfo:
        await _cmd_tool_invoke(
            server, client, protocol.command("tool.invoke", {"name": "x", "args": None}))
    assert not isinstance(excinfo.value, ProtocolError)


async def test_repeated_auth_sends_only_one_result(settings, bus):
    class _Conn:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send(self, raw: str) -> None:
            self.sent.append(raw)

    conn = _Conn()
    client = Client(conn, "c1")  # type: ignore[arg-type]
    client.authed = True
    server = WSServer(settings, bus)

    await server._dispatch(client, protocol.command("auth", {"token": ""}))

    assert len(conn.sent) == 1
    assert json.loads(conn.sent[0])["type"] == "result"


async def test_auth_timeout_task_is_cancelled_on_stop(settings, bus):
    """The timeout helper must exit quietly when its connection task is cancelled."""
    server = WSServer(settings, bus)
    client = Client(SimpleNamespace(), "c1")  # type: ignore[arg-type]
    task = asyncio.create_task(server._enforce_auth_timeout(client, 10))
    await asyncio.sleep(0)
    task.cancel()
    assert await task is None
