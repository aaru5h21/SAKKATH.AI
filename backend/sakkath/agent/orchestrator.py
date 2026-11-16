"""The reasoning loop: transcript → memory context → LLM → tools → reply.

One utterance, end to end:

    chat.request / voice.utterance
      → assistant.state THINKING
      → memory (recent context + facts + preferences + keyword search)
      → LLM (with tool schemas)
      → tool calls?  executor (validate → permission → confirm → timeout)
      → assistant.state EXECUTING while tools run
      → repeat LLM until it answers
      → memory saved
      → chat.response + assistant.transcript
      → voice.speak  (pipeline sets SPEAKING → IDLE)

Every step logs with the request's correlation id so a single utterance can be
traced through ``logs/sakkath.jsonl``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from sakkath.config import Settings
from sakkath.errors import LLMError, LLMUnavailableError, NotConfiguredError
from sakkath.events.bus import EventBus
from sakkath.events.types import AssistantState, Event, Topics
from sakkath.llm.base import ChatMessage, LLMProvider, LLMResponse, ToolCall
from sakkath.logging_setup import get_logger
from sakkath.memory.manager import MemoryManager
from sakkath.tools.executor import ACTOR_USER, ToolExecutor
from sakkath.tools.registry import ToolRegistry
from sakkath.voice.pipeline import VoicePipeline

log = get_logger("agent.orchestrator")

MAX_TOOL_ROUNDS = 4


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        bus: EventBus,
        llm: LLMProvider,
        memory: MemoryManager,
        executor: ToolExecutor,
        registry: ToolRegistry,
        voice: VoicePipeline | None = None,
        reminders: Any | None = None,
    ) -> None:
        self.settings = settings
        self.bus = bus
        self.llm = llm
        self.memory = memory
        self.executor = executor
        self.registry = registry
        self.voice = voice
        self.reminders = reminders
        self.state = AssistantState.IDLE
        self._subs: list[str] = []
        self._busy = False
        self._current_task: asyncio.Task[Any] | None = None
        self._stopped_turn = False

    # ------------------------------------------------------------------ life
    async def start(self) -> None:
        self._subs.append(self.bus.subscribe(Topics.CHAT_REQUEST, self._on_chat_request,
                                             source="orchestrator"))
        self._subs.append(self.bus.subscribe(Topics.VOICE_UTTERANCE, self._on_voice_utterance,
                                             source="orchestrator"))
        self._subs.append(self.bus.subscribe(Topics.REMINDER_FIRED, self._on_reminder_fired,
                                             source="orchestrator"))
        self._subs.append(self.bus.subscribe(Topics.ASSISTANT_STOP, self._on_stop,
                                             source="orchestrator"))
        log.info("orchestrator ready", extra={"tools": len(self.registry)})

    async def stop(self) -> None:
        for sub in self._subs:
            self.bus.unsubscribe(sub)
        self._subs.clear()

    # -------------------------------------------------------------- inbound
    async def _on_chat_request(self, event: Event) -> None:
        text = str(event.data.get("text", "")).strip()
        if not text:
            return
        await self.handle(
            text,
            source=str(event.data.get("source", "text")),
            client_id=str(event.data.get("client_id") or "") or None,
            correlation_id=event.correlation_id or event.event_id,
        )

    async def _on_voice_utterance(self, event: Event) -> None:
        text = str(event.data.get("text", "")).strip()
        if not text:
            return
        await self.handle(text, source="voice",
                          correlation_id=event.correlation_id or event.event_id)

    async def _on_reminder_fired(self, event: Event) -> None:
        settings = getattr(self.settings, "reminders", None)
        if settings is not None and not getattr(settings, "announce", True):
            return
        reminder = event.data.get("reminder") or {}
        text = str(reminder.get("text", "")).strip()
        if not text:
            return
        await self.announce(
            f"Reminder: {text}",
            correlation_id=event.correlation_id or event.event_id,
        )

    async def _on_stop(self, _event: Event) -> None:
        self.request_stop()

    def request_stop(self) -> None:
        """Cancel the active turn without touching a newer request."""
        task = self._current_task
        self._stopped_turn = True
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    # ------------------------------------------------------------ main flow
    async def handle(self, text: str, *, source: str = "text",
                     correlation_id: str | None = None,
                     client_id: str | None = None,
                     initiated_by: str = ACTOR_USER) -> str:
        cid = correlation_id or f"req-{int(time.time() * 1000)}"
        if self._busy:
            busy_text = "I'm still working on the previous request."
            await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT, {
                "role": "assistant", "text": busy_text,
                "final": True, "error": "busy",
            }, source="orchestrator", correlation_id=cid)
            await self.bus.publish(Topics.CHAT_RESPONSE, {
                "text": busy_text, "source": source, "duration_s": 0.0,
                "error": "busy",
            }, source="orchestrator", correlation_id=cid)
            return ""
        self._busy = True
        self._stopped_turn = False
        self._current_task = asyncio.current_task()
        started = time.monotonic()
        log.info("request received", extra={"correlation_id": cid, "source": source,
                                            "text": text[:200]})

        reply = ""
        try:
            reply = await self._run(text, source, cid, initiated_by, client_id)
        except asyncio.CancelledError:
            reply = "Stopped."
            self._stopped_turn = True
            log.info("request stopped", extra={"correlation_id": cid})
        except NotConfiguredError as exc:
            log.warning("request not configured", extra={"correlation_id": cid,
                                                         "reason": exc.message})
            reply = f"Configuration required: {exc.message}"
            await self._set_state(AssistantState.ERROR)
        except LLMUnavailableError as exc:
            log.warning("LLM unavailable", extra={"correlation_id": cid,
                                                  "reason": exc.message})
            reply = f"I can't reach the language model right now ({exc.message})."
            await self._set_state(AssistantState.ERROR)
        except LLMError as exc:
            log.warning("LLM error", extra={"correlation_id": cid,
                                            "reason": exc.message})
            reply = f"The language model rejected the request ({exc.message})."
            await self._set_state(AssistantState.ERROR)
        except Exception:  # noqa: BLE001
            log.error("request failed", extra={"correlation_id": cid}, exc_info=True)
            reply = "Something went wrong while handling that request; see the logs."
            await self._set_state(AssistantState.ERROR)
        finally:
            self._busy = False
            self._current_task = None

        await self.bus.publish(Topics.CHAT_RESPONSE, {
            "text": reply, "source": source,
            "duration_s": round(time.monotonic() - started, 3),
            "stopped": self._stopped_turn,
        }, source="orchestrator", correlation_id=cid)

        if reply and not self._stopped_turn:
            await self._speak(reply, cid)
        elif self.voice is not None and (self._stopped_turn or not reply):
            self.voice.player.cancel()
            if self._stopped_turn or self.state != AssistantState.IDLE:
                await self._set_state(AssistantState.IDLE)
        log.info("request finished", extra={"correlation_id": cid,
                                            "duration_s": round(time.monotonic() - started, 3)})
        return reply

    # ---------------------------------------------------------- the LLM loop
    async def _run(self, text: str, source: str, cid: str,
                   initiated_by: str, client_id: str | None) -> str:
        await self._set_state(AssistantState.THINKING)

        # --- memory: short-term context, explicit facts, preferences, search
        history = await self.memory.recent_context()
        facts_text = await self.memory.facts_text()
        preferences = await self.memory.get_preferences()
        search_text = ""
        if any(len(w) > 3 for w in text.split()):
            search_text = await self.memory.search_text(text, limit=5)

        await self.memory.remember_turn("user", text, metadata={"source": source})

        reminders_text = ""
        if self.reminders is not None:
            try:
                reminders_text = await self.reminders.upcoming_text()
            except Exception:  # pragma: no cover - prompt must never fail
                log.warning("could not load reminders", exc_info=True)

        system = self._build_system_prompt(
            facts_text, preferences, search_text, reminders_text)

        messages: list[ChatMessage] = [ChatMessage(role="system", content=system)]
        messages.extend(ChatMessage(role=t["role"], content=t["content"]) for t in history)
        messages.append(ChatMessage(role="user", content=text))

        tools = self.registry.llm_schemas()
        final_text = ""

        for round_no in range(MAX_TOOL_ROUNDS):
            response = await self.llm.chat(messages, tools=tools)
            log.info("llm round complete", extra={
                "correlation_id": cid, "round": round_no,
                "tool_calls": [tc.name for tc in response.tool_calls],
                "finish": response.finish_reason,
                "usage": response.usage,
            })

            if not response.wants_tools:
                final_text = (response.text or "").strip()
                break

            messages.append(ChatMessage(role="assistant",
                                        content=response.text or None,
                                        tool_calls=response.tool_calls))
            await self._set_state(AssistantState.EXECUTING)
            for call in response.tool_calls:
                tool_text = await self._execute_tool(
                    call, cid, initiated_by, client_id)
                messages.append(ChatMessage(role="tool", content=tool_text,
                                            tool_call_id=call.id,
                                            name=call.name))
            await self._set_state(AssistantState.THINKING)
        else:
            final_text = ("I reached the tool-call limit before finishing. "
                          "Try rephrasing with a more specific request.")

        if not final_text:
            final_text = "The model returned an empty response."

        await self.memory.remember_turn("assistant", final_text,
                                        metadata={"source": source})
        await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT, {
            "role": "assistant", "text": final_text, "final": True,
        }, source="orchestrator", correlation_id=cid)
        return final_text

    async def _execute_tool(self, call: ToolCall, cid: str,
                            initiated_by: str, client_id: str | None) -> str:
        """Run one tool call and return text for the LLM (never raw exceptions)."""
        log.info("tool call requested", extra={
            "correlation_id": cid, "tool": call.name, "tool_args": call.arguments})
        # The user initiated this request; the model only proposes the action.
        result = await self.executor.execute(
            call.name,
            call.arguments,
            initiated_by=initiated_by,
            correlation_id=cid,
            client_id=client_id,
        )
        return result.as_text()

    # -------------------------------------------------------------- outputs
    async def announce(self, text: str, *, correlation_id: str | None = None,
                       speak: bool = True) -> None:
        """Push an unprompted announcement (reminders) to HUD and voice."""
        text = (text or "").strip()
        if not text:
            return
        cid = correlation_id or f"announce-{int(time.time() * 1000)}"
        await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT, {
            "role": "assistant", "text": text, "final": True,
            "source": "reminder",
        }, source="orchestrator", correlation_id=cid)
        await self.bus.publish(Topics.CHAT_RESPONSE, {
            "text": text, "source": "reminder", "duration_s": 0.0,
        }, source="orchestrator", correlation_id=cid)
        try:
            await self.memory.remember_turn(
                "assistant", text, metadata={"source": "reminder"})
        except Exception:  # pragma: no cover - announcements must not fail
            log.warning("could not store reminder announcement", exc_info=True)
        if speak and self.voice is not None and self.voice.available:
            await self.bus.publish(Topics.VOICE_SPEAK, {"text": text},
                                   source="orchestrator", correlation_id=cid)
        elif not self._busy:
            await self._set_state(AssistantState.IDLE)

    async def _speak(self, text: str, cid: str) -> None:
        if self.voice is not None and self.voice.available:
            await self.bus.publish(Topics.VOICE_SPEAK, {"text": text},
                                   source="orchestrator", correlation_id=cid)
            return
        # No audio path: settle back to IDLE so the UI doesn't hang in THINKING.
        await self._set_state(AssistantState.IDLE)

    async def _set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        await self.bus.publish(Topics.ASSISTANT_STATE, {"state": state},
                               source="orchestrator")

    # ---------------------------------------------------------------- prompt
    def _build_system_prompt(self, facts: str, preferences: dict[str, str],
                             search: str, reminders: str = "") -> str:
        parts = [self.settings.llm.system_prompt,
                 f"Current time: {time.strftime('%Y-%m-%d %H:%M:%S')}."]
        if preferences:
            pref = "\n".join(f"- {k}: {v}" for k, v in sorted(preferences.items()))
            parts.append(f"User preferences:\n{pref}")
        if facts:
            parts.append(facts)
        if search:
            parts.append(f"Potentially relevant memories:\n{search}")
        if reminders:
            parts.append(
                "Upcoming reminders (use cancel_reminder/snooze_reminder with "
                f"these ids when asked):\n{reminders}")
        parts.append(
            "When a task requires a tool, call it. Prefer one tool call per turn. "
            "Do not claim an action happened unless the tool result says OK. "
            "You can move the mouse, click, type, press keys, read/write files in "
            "the workspace, run allow-listed commands, and read the screen with "
            "OCR. Screen reading and destructive actions require the user's "
            "confirmation; wait for the tool result instead of assuming success. "
            "When clicking text, prefer click_text_on_screen; when you need to "
            "inspect first, use find_text_on_screen then click with the returned "
            "coordinates."
        )
        return "\n\n".join(parts)
