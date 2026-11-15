"""Wire-protocol envelope tests (shared with frontend/src/core/protocol.js)."""

import json
from types import SimpleNamespace

import pytest

from sakkath.errors import ProtocolError
from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.transport import protocol
from sakkath.transport.server import _cmd_tool_confirm


def test_command_roundtrip():
    msg = protocol.command("chat.submit", {"text": "hi"}, msg_id="abc")
    assert msg.type == "command"
    assert msg.topic == "chat.submit"
    assert msg.v == protocol.PROTOCOL_VERSION

    decoded = protocol.decode(msg.to_json())
    assert decoded.id == "abc"
    assert decoded.topic == "chat.submit"
    assert decoded.data == {"text": "hi"}
    assert decoded.type == "command"


def test_hello_frame_shape():
    msg = protocol.hello({"server": "sakkath"})
    decoded = protocol.decode(msg.to_json())
    assert decoded.type == "hello"
    assert decoded.data["server"] == "sakkath"


def test_event_and_error_helpers():
    ev = protocol.event("assistant.state", {"state": "IDLE"}, correlation_id="c1")
    assert ev.type == "event"
    assert ev.data["correlation_id"] == "c1"

    err = protocol.error_message("x", "boom", "it broke", detail={"k": 1})
    assert err.type == "error"
    assert err.data["code"] == "boom"
    assert err.data["detail"] == {"k": 1}


@pytest.mark.parametrize("raw", [
    "not json",
    "[]",
    json.dumps({"type": "nope"}),
    json.dumps({"type": "command", "topic": 5}),
    json.dumps({"type": "command", "data": []}),
    json.dumps({"type": "command", "v": 999}),
])
def test_invalid_frames_rejected(raw):
    with pytest.raises(ProtocolError):
        protocol.decode(raw)


@pytest.mark.parametrize("ts", ["soon", [], {}])
def test_malformed_timestamp_rejected(ts):
    raw = json.dumps({"type": "command", "topic": "x", "ts": ts})
    with pytest.raises(ProtocolError, match="ts must be a number"):
        protocol.decode(raw)


def test_oversized_frame_rejected():
    huge = json.dumps({"type": "command", "topic": "x", "data": {"p": "a" * (protocol.MAX_MESSAGE_BYTES + 10)}})
    with pytest.raises(ProtocolError):
        protocol.decode(huge)


async def test_tool_confirmation_rejects_truthy_non_boolean():
    server = SimpleNamespace(bus=EventBus())
    client = SimpleNamespace(id="c1")
    message = protocol.command("tool.confirm", {"call_id": "x", "approved": "false"})
    with pytest.raises(ProtocolError):
        await _cmd_tool_confirm(server, client, message)


async def test_tool_confirmation_accepts_real_boolean():
    bus = EventBus()
    server = SimpleNamespace(bus=bus)
    client = SimpleNamespace(id="c1")
    seen: list[dict] = []
    bus.subscribe(Topics.TOOL_CONFIRMED, lambda e: seen.append(e.data))

    result = await _cmd_tool_confirm(
        server, client, protocol.command("tool.confirm", {"call_id": "x", "approved": False}))

    assert result["approved"] is False
    assert seen == [{"call_id": "x", "approved": False, "decided_by": "c1"}]
