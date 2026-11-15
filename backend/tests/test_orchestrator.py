"""Orchestrator end-to-end behaviour driven by a scripted (fake) LLM.

No network, no real model: each scripted step is returned verbatim so the
tool loop, memory writing, confirmation gate and error handling can be
asserted deterministically.
"""

from __future__ import annotations

import asyncio

from sakkath.agent.orchestrator import Orchestrator
from sakkath.errors import LLMUnavailableError
from sakkath.events.types import Topics
from sakkath.llm.base import LLMProvider, LLMResponse, ToolCall
from sakkath.memory import MemoryManager, MemoryPolicy, SQLiteMemoryStore
from sakkath.tools.executor import ToolExecutor
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolResult, ToolSpec


class ScriptedLLM(LLMProvider):
    name = "scripted"

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[list[tuple[str, str | None]]] = []

    async def chat(self, messages, tools=None, *, temperature=None, max_tokens=None):
        self.calls.append([(m.role, m.content) for m in messages])
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def _tool_registry(*, seen=None, confirm=False, permission=PermissionLevel.READ):
    registry = ToolRegistry()
    ran: list[dict] = []

    async def handler(args, ctx):
        ran.append(args)
        if seen is not None:
            seen.append(args)
        return ToolResult.success({"echo": args.get("value")})

    registry.register(ToolSpec(
        name="echo_value",
        description="echo a value back",
        parameters={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        },
        handler=handler,
        permission=permission,
        risk=5,
        requires_confirmation=confirm,
    ))
    return registry, ran


async def _build(settings, bus, llm, registry=None, reminders=None):
    store = SQLiteMemoryStore(settings.memory.path)
    memory = MemoryManager(
        store, MemoryPolicy(settings.memory.store_sensitive), settings, bus)
    await memory.startup()
    registry = registry or ToolRegistry()
    executor = ToolExecutor(registry, bus, settings)
    orch = Orchestrator(
        settings, bus, llm, memory, executor, registry, reminders=reminders)
    return orch, memory, executor


async def test_plain_reply_is_published_and_stored(settings, bus):
    llm = ScriptedLLM([LLMResponse(text="Hello, Sir.")])
    orch, memory, executor = await _build(settings, bus, llm)

    responses: list[dict] = []
    transcripts: list[dict] = []
    states: list[str] = []
    bus.subscribe(Topics.CHAT_RESPONSE, lambda event: responses.append(event.data))
    bus.subscribe(Topics.ASSISTANT_TRANSCRIPT,
                  lambda event: transcripts.append(event.data))
    bus.subscribe(Topics.ASSISTANT_STATE,
                  lambda event: states.append(event.data["state"]))

    reply = await orch.handle("hi", correlation_id="r1")

    assert reply == "Hello, Sir."
    assert responses[-1]["text"] == "Hello, Sir."
    assert responses[-1]["duration_s"] >= 0.0
    assert any(t["role"] == "assistant" and t["text"] == "Hello, Sir."
               for t in transcripts)
    assert states[0] == "THINKING" and states[-1] == "IDLE"

    history = await memory.recent_context()
    assert [(m["role"], m["content"]) for m in history] == [
        ("user", "hi"), ("assistant", "Hello, Sir.")]

    executor.close()


async def test_tool_call_is_executed_and_result_fed_back(settings, bus):
    seen: list[dict] = []
    registry, _ran = _tool_registry(seen=seen)
    llm = ScriptedLLM([
        LLMResponse(text="", finish_reason="tool_calls",
                    tool_calls=[ToolCall(id="t1", name="echo_value",
                                         arguments={"value": "x"})]),
        LLMResponse(text="It echoed x."),
    ])
    orch, _memory, executor = await _build(settings, bus, llm, registry)
    states: list[str] = []
    bus.subscribe(Topics.ASSISTANT_STATE,
                  lambda event: states.append(event.data["state"]))

    reply = await orch.handle("please echo x", correlation_id="r2")

    assert reply == "It echoed x."
    assert seen == [{"value": "x"}]
    assert "EXECUTING" in states
    # second round sees system, user, assistant(tool_calls) and tool result
    assert [role for role, _ in llm.calls[1]] == ["system", "user", "assistant", "tool"]
    tool_content = llm.calls[1][-1][1] or ""
    assert tool_content.startswith("OK:") and "x" in tool_content

    executor.close()


async def test_unconfirmed_tool_is_denied_fail_closed(settings, bus):
    settings.tools.confirmation_timeout_s = 0.05
    registry, ran = _tool_registry(confirm=True)
    llm = ScriptedLLM([
        LLMResponse(text="", finish_reason="tool_calls",
                    tool_calls=[ToolCall(id="t1", name="echo_value",
                                         arguments={"value": "x"})]),
        LLMResponse(text="Understood."),
    ])
    orch, _memory, executor = await _build(settings, bus, llm, registry)
    pending: list[dict] = []
    bus.subscribe(Topics.TOOL_PENDING, lambda event: pending.append(event.data))

    reply = await orch.handle("echo x", correlation_id="r3")

    assert reply == "Understood."
    assert pending, "a confirmation request should have been published"
    assert pending[0]["tool"] == "echo_value"
    assert ran == [], "the tool must not run without approval"
    tool_content = (llm.calls[1][-1][1] or "").lower()
    assert "failed" in tool_content and "not confirmed" in tool_content

    executor.close()


async def test_llm_failure_becomes_a_reply_and_error_state(settings, bus):
    llm = ScriptedLLM([LLMUnavailableError("boom")])
    orch, _memory, executor = await _build(settings, bus, llm)
    states: list[str] = []
    bus.subscribe(Topics.ASSISTANT_STATE,
                  lambda event: states.append(event.data["state"]))

    reply = await orch.handle("hi", correlation_id="r4")

    assert "can't reach" in reply and "boom" in reply
    assert "ERROR" in states

    executor.close()


async def test_llm_error_reply_is_user_visible(settings, bus):
    from sakkath.errors import LLMError

    llm = ScriptedLLM([LLMError("credentials rejected — check the API key")])
    orch, _memory, executor = await _build(settings, bus, llm)

    reply = await orch.handle("hi", correlation_id="r5")

    assert "credentials rejected" in reply
    assert "Something went wrong" not in reply

    executor.close()


async def test_concurrent_request_is_rejected_as_busy(settings, bus):
    gate = asyncio.Event()

    class _SlowLLM(ScriptedLLM):
        async def chat(self, messages, tools=None, *, temperature=None, max_tokens=None):
            await gate.wait()
            return LLMResponse(text="done")

    llm = _SlowLLM([])
    orch, _memory, executor = await _build(settings, bus, llm)
    responses: list[dict] = []
    bus.subscribe(Topics.CHAT_RESPONSE, lambda event: responses.append(event.data))

    first = asyncio.create_task(orch.handle("one", correlation_id="a"))
    await asyncio.sleep(0)

    second = await orch.handle("two", correlation_id="b")
    assert second == ""
    assert any(r.get("error") == "busy" for r in responses)

    gate.set()
    assert await asyncio.wait_for(first, timeout=2.0) == "done"

    executor.close()

class FakeReminders:
    def __init__(self, text=""):
        self.text = text

    async def upcoming_text(self):
        return self.text


async def test_upcoming_reminders_are_added_to_the_system_prompt(settings, bus):
    llm = ScriptedLLM([LLMResponse(text="Noted.")])
    orch, _memory, executor = await _build(
        settings, bus, llm,
        reminders=FakeReminders("- [rem_1] 2026-11-15 18:00 buy milk"))

    await orch.handle("what is next?", correlation_id="rem1")

    system_prompt = llm.calls[0][0][1] or ""
    assert "Upcoming reminders" in system_prompt
    assert "buy milk" in system_prompt
    assert "rem_1" in system_prompt

    executor.close()


async def test_fired_reminder_is_announced_and_stored(settings, bus):
    settings.reminders.announce = True
    llm = ScriptedLLM([])
    orch, memory, executor = await _build(settings, bus, llm, reminders=FakeReminders())
    await orch.start()
    responses: list[dict] = []
    transcripts: list[dict] = []
    bus.subscribe(Topics.CHAT_RESPONSE, lambda event: responses.append(event.data))
    bus.subscribe(Topics.ASSISTANT_TRANSCRIPT,
                  lambda event: transcripts.append(event.data))

    await bus.publish(
        Topics.REMINDER_FIRED,
        {"reminder": {"id": "rem_1", "text": "drink water"}},
        source="test", correlation_id="fire-1")

    assert responses[-1]["source"] == "reminder"
    assert responses[-1]["text"] == "Reminder: drink water"
    assert any(t["text"] == "Reminder: drink water" for t in transcripts)

    history = await memory.recent_context()
    assert any(m["content"] == "Reminder: drink water" for m in history)

    await orch.stop()
    executor.close()
