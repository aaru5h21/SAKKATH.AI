"""Tool registry, executor pipeline, permissions and confirmation flow."""

import asyncio

import pytest

from sakkath.errors import ToolValidationError
from sakkath.events.types import Topics
from sakkath.tools.executor import (
    ACTOR_ASSISTANT,
    ACTOR_SYSTEM,
    ACTOR_USER,
    ToolExecutor,
)
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import (
    PermissionLevel,
    ToolResult,
    ToolSpec,
)


def _spec(name, *, handler, permission=PermissionLevel.READ, risk=10,
          confirm=None, params=None):
    return ToolSpec(
        name=name,
        description=f"test tool {name}",
        parameters=params or {
            "type": "object", "properties": {}, "required": [],
            "additionalProperties": False,
        },
        handler=handler,
        permission=permission,
        risk=risk,
        requires_confirmation=confirm,
    )


async def _ok(args, ctx):
    return ToolResult.success({"echo": args})


async def test_registry_dedup_and_lookup():
    reg = ToolRegistry()
    reg.register(_spec("alpha", handler=_ok))
    assert reg.has("alpha") and reg.names() == ["alpha"]
    with pytest.raises(ToolValidationError):
        reg.register(_spec("alpha", handler=_ok))
    reg.register(_spec("alpha", handler=_ok), replace=True)   # allowed now
    with pytest.raises(Exception):
        reg.get("missing")


async def test_unknown_tool_returns_structured_failure(bus, settings):
    ex = ToolExecutor(ToolRegistry(), bus, settings)
    result = await ex.execute("missing_tool", {}, initiated_by=ACTOR_USER)
    assert not result.ok
    assert "no such tool" in result.error
    ex.close()


async def test_read_tool_runs_for_assistant(bus, settings):
    reg = ToolRegistry()
    reg.register(_spec("read_it", handler=_ok))
    ex = ToolExecutor(reg, bus, settings)
    result = await ex.execute("read_it", {}, initiated_by=ACTOR_ASSISTANT)
    assert result.ok and result.data == {"echo": {}}
    ex.close()


async def test_system_tool_denied_for_assistant(bus, settings):
    reg = ToolRegistry()
    reg.register(_spec("launch", handler=_ok, permission=PermissionLevel.SYSTEM, risk=30))
    ex = ToolExecutor(reg, bus, settings)
    denied = await ex.execute("launch", {}, initiated_by=ACTOR_ASSISTANT)
    assert not denied.ok and "requires initiator" in denied.error
    allowed = await ex.execute("launch", {}, initiated_by=ACTOR_USER)
    assert allowed.ok
    ex.close()


async def test_validation_rejects_bad_args(bus, settings):
    reg = ToolRegistry()
    params = {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
        "additionalProperties": False,
    }
    reg.register(_spec("counted", handler=_ok, params=params))
    ex = ToolExecutor(reg, bus, settings)
    missing = await ex.execute("counted", {}, initiated_by=ACTOR_USER)
    assert not missing.ok and "invalid arguments" in missing.error
    wrong = await ex.execute("counted", {"count": "x"}, initiated_by=ACTOR_USER)
    assert not wrong.ok
    ok = await ex.execute("counted", {"count": 3}, initiated_by=ACTOR_USER)
    assert ok.ok
    ex.close()


async def test_confirmation_approved(bus, settings):
    reg = ToolRegistry()
    reg.register(_spec("risky", handler=_ok, risk=90, confirm=True))
    ex = ToolExecutor(reg, bus, settings)

    async def approve(event):
        await bus.publish(Topics.TOOL_CONFIRMED, {
            "call_id": event.data["call_id"], "approved": True,
        })

    bus.subscribe(Topics.TOOL_PENDING, approve)
    result = await ex.execute("risky", {}, initiated_by=ACTOR_SYSTEM)
    assert result.ok
    ex.close()


async def test_confirmation_must_come_from_owning_client(bus, settings):
    settings.tools.confirmation_timeout_s = 0.1
    reg = ToolRegistry()
    reg.register(_spec("owned", handler=_ok, risk=90, confirm=True))
    ex = ToolExecutor(reg, bus, settings)

    async def intruder(event):
        await bus.publish(Topics.TOOL_CONFIRMED, {
            "call_id": event.data["call_id"], "approved": True, "decided_by": "other",
        })

    bus.subscribe(Topics.TOOL_PENDING, intruder)
    result = await ex.execute("owned", {}, initiated_by=ACTOR_SYSTEM, client_id="owner")

    assert not result.ok
    assert "not confirmed" in result.error
    ex.close()


async def test_owning_client_can_confirm(bus, settings):
    reg = ToolRegistry()
    reg.register(_spec("owned2", handler=_ok, risk=90, confirm=True))
    ex = ToolExecutor(reg, bus, settings)

    async def owner(event):
        await bus.publish(Topics.TOOL_CONFIRMED, {
            "call_id": event.data["call_id"], "approved": True,
            "decided_by": event.data["client_id"],
        })

    bus.subscribe(Topics.TOOL_PENDING, owner)
    result = await ex.execute("owned2", {}, initiated_by=ACTOR_SYSTEM, client_id="owner")

    assert result.ok
    ex.close()


async def test_confirmation_denied_and_timeout(bus, settings):
    settings.tools.confirmation_timeout_s = 0.2
    reg = ToolRegistry()
    reg.register(_spec("risky2", handler=_ok, risk=90, confirm=True))
    ex = ToolExecutor(reg, bus, settings)

    # no responder → fail-closed after timeout
    result = await ex.execute("risky2", {}, initiated_by=ACTOR_SYSTEM)
    assert not result.ok and "not confirmed" in result.error

    # explicit deny
    async def deny(event):
        await bus.publish(Topics.TOOL_CONFIRMED, {
            "call_id": event.data["call_id"], "approved": False,
        })

    bus.subscribe(Topics.TOOL_PENDING, deny)
    result2 = await ex.execute("risky2", {}, initiated_by=ACTOR_SYSTEM)
    assert not result2.ok
    ex.close()


async def test_confirmation_safety_floor_overrides_spec_flag(bus, settings):
    settings.tools.confirmation_timeout_s = 0.05
    reg = ToolRegistry()
    reg.register(_spec("explicit_no", handler=_ok,
                       permission=PermissionLevel.SYSTEM, risk=60, confirm=False))
    reg.register(_spec("derived_yes", handler=_ok,
                       permission=PermissionLevel.SYSTEM, risk=60, confirm=None))
    reg.register(_spec("derived_no", handler=_ok,
                       permission=PermissionLevel.SYSTEM, risk=10, confirm=None))
    reg.register(_spec("explicit_yes", handler=_ok,
                       permission=PermissionLevel.SYSTEM, risk=10, confirm=True))
    ex = ToolExecutor(reg, bus, settings)

    # High-risk SYSTEM tools always prompt, even with an explicit False flag.
    explicit_no = await ex.execute("explicit_no", {}, initiated_by=ACTOR_USER)
    assert not explicit_no.ok and "not confirmed" in explicit_no.error

    # None derives from permission/risk: high risk prompts, low risk does not.
    derived = await ex.execute("derived_yes", {}, initiated_by=ACTOR_USER)
    assert not derived.ok and "not confirmed" in derived.error
    assert (await ex.execute("derived_no", {}, initiated_by=ACTOR_USER)).ok

    # An explicit True still forces confirmation below the threshold.
    explicit_yes = await ex.execute("explicit_yes", {}, initiated_by=ACTOR_USER)
    assert not explicit_yes.ok and "not confirmed" in explicit_yes.error
    ex.close()


async def test_tool_timeout_is_reported(bus, settings):
    async def slow(args, ctx):
        await asyncio.sleep(1.0)
        return ToolResult.success({})

    spec = _spec("slowpoke", handler=slow)
    spec.timeout_s = 0.1
    reg = ToolRegistry()
    reg.register(spec)
    ex = ToolExecutor(reg, bus, settings)
    result = await ex.execute("slowpoke", {}, initiated_by=ACTOR_USER)
    assert not result.ok and "exceeded" in result.error
    ex.close()


async def test_builtin_system_info_runs_read_only(bus, settings):
    from sakkath.tools.builtin import register_builtin_tools

    reg = ToolRegistry()
    register_builtin_tools(reg)
    ex = ToolExecutor(reg, bus, settings)
    result = await ex.execute("get_system_information", {}, initiated_by=ACTOR_ASSISTANT)
    assert result.ok
    assert "hostname" in result.data and "system" in result.data
    ex.close()


def test_open_website_validates_scheme_and_blocklist():
    from sakkath.errors import ToolExecutionError
    from sakkath.tools.builtin.open_website import validate_url

    allowed = ["http", "https"]
    blocked = ["evil.com"]

    assert validate_url("https://example.com/a", allowed, blocked) == "https://example.com/a"
    # scheme comparison is case-insensitive regardless of config casing
    assert validate_url("HTTPS://example.com", allowed, blocked)
    assert validate_url("https://example.com", ["HTTP", "HTTPS"], blocked)

    with pytest.raises(ToolExecutionError):
        validate_url("javascript:alert(1)", allowed, blocked)
    with pytest.raises(ToolExecutionError):
        validate_url("https://evil.com", allowed, blocked)
    with pytest.raises(ToolExecutionError):
        validate_url("https://sub.evil.com", allowed, blocked)
    # a trailing root dot must not bypass the blocklist
    with pytest.raises(ToolExecutionError):
        validate_url("https://evil.com./x", allowed, blocked)
    with pytest.raises(ToolExecutionError):
        validate_url("https://sub.evil.com.", allowed, blocked)


def test_disk_root_targets_system_drive(monkeypatch):
    import os

    from sakkath.tools.builtin import system_info

    if os.name == "nt":
        monkeypatch.setenv("SystemDrive", "C:")
        assert system_info._disk_root() == "C:\\"
    else:
        assert system_info._disk_root() == "/"


async def test_open_application_reaps_the_child(monkeypatch, settings):
    from sakkath.tools.builtin import open_application as mod
    from sakkath.tools.types import ToolContext

    waited = asyncio.Event()

    class _Proc:
        pid = 4242

        async def wait(self):
            waited.set()
            return 0

    async def _fake_exec(*argv, **kwargs):
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(mod, "resolve_executable", lambda _name: "fake-exe")
    settings.tools.applications = {"fake": ["fake-exe"]}

    ctx = ToolContext(correlation_id="c", initiated_by=ACTOR_SYSTEM,
                      settings=settings, call_id="call")
    result = await mod._open_application({"name": "fake"}, ctx)

    assert result.ok and result.data["pid"] == 4242
    await asyncio.wait_for(waited.wait(), timeout=1.0)
