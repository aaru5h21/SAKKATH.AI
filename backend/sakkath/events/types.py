"""Event envelope and topic constants.

All cross-module communication flows through :class:`sakkath.events.bus.EventBus`
using these topics. Topics are namespaced strings; ``*`` wildcards are supported
at subscription time (e.g. ``tool.*``).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

PROTOCOL_VERSION = 1


@dataclass(slots=True)
class Event:
    """A single occurrence on the bus."""

    topic: str
    data: dict[str, Any] = field(default_factory=dict)
    source: str = "unknown"
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    ts: float = field(default_factory=time.time)
    correlation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_id": self.event_id,
            "topic": self.topic,
            "ts": self.ts,
            "source": self.source,
            "data": self.data,
        }
        if self.correlation_id:
            payload["correlation_id"] = self.correlation_id
        return payload


class Topics:
    """Central catalogue of event topics (single source of truth)."""

    # system
    SYSTEM_STARTUP = "system.startup"
    SYSTEM_SHUTDOWN = "system.shutdown"
    SYSTEM_ERROR = "system.error"

    # chat / agent
    CHAT_REQUEST = "chat.request"          # inbound user text
    CHAT_RESPONSE = "chat.response"        # final assistant reply
    ASSISTANT_STATE = "assistant.state"    # IDLE|LISTENING|THINKING|SPEAKING|EXECUTING|ERROR
    ASSISTANT_TRANSCRIPT = "assistant.transcript"
    ASSISTANT_STOP = "assistant.stop"      # cancel the current turn / playback

    # tools
    TOOL_REGISTERED = "tool.registered"
    TOOL_PENDING = "tool.pending"          # needs confirmation
    TOOL_CONFIRMED = "tool.confirmed"      # answer to a pending call
    TOOL_STATUS = "tool.status"
    TOOL_EXECUTED = "tool.executed"

    # memory
    MEMORY_SAVED = "memory.saved"
    MEMORY_SEARCHED = "memory.searched"
    MEMORY_DELETED = "memory.deleted"

    # reminders
    REMINDER_CREATED = "reminder.created"
    REMINDER_FIRED = "reminder.fired"
    REMINDER_CANCELLED = "reminder.cancelled"
    REMINDER_SNOOZED = "reminder.snoozed"
    REMINDER_LIST = "reminder.list"

    # voice
    VOICE_STATE = "voice.state"            # IDLE|LISTENING|THINKING|SPEAKING
    VOICE_PARTIAL = "voice.partial"        # streaming partial transcript
    VOICE_WAKE = "voice.wake"
    VOICE_UTTERANCE = "voice.utterance"    # final user utterance
    VOICE_BARGE_IN = "voice.barge_in"
    VOICE_SPEAK = "voice.speak"            # request to speak response text
    VOICE_LINE = "voice.line"              # one spoken line, emitted before TTS
    VOICE_SKIPPED = "voice.skipped"        # feature disabled / not configured
    VOICE_ERROR = "voice.error"            # provider or playback failure
    VOICE_TOGGLE = "voice.toggle"          # enable/disable at runtime (command)
    VOICE_PTT = "voice.ptt"                # push-to-talk press/release
    AUDIO_FRAME = "audio.frame"            # normalized analysis for visualization

    # vision / gestures
    GESTURE_EVENT = "gesture.event"
    HAND_CURSOR = "hand.cursor"
    CAMERA_STATE = "camera.state"
    VISION_TOGGLE = "vision.toggle"    # enable/disable camera tracking (command)

    # frontend / ui
    UI_PANEL = "ui.panel"
    UI_CURSOR = "ui.cursor"
    UI_VISUAL = "ui.visual"          # structured explanation shown in the HUD
    UI_TOAST = "ui.toast"            # transient status/notification in the HUD
    UI_COMPANION = "ui.companion"    # configure the desktop companion overlay
    UI_ANNOTATE = "ui.annotate"      # draw transient shapes on the desktop
    UI_TOGGLE_VISIBLE = "ui.toggle_visible"  # show/hide the main interface
    UI_QUICK_ASK = "ui.quick_ask"            # cursor-adjacent text prompt
    SCREEN_ASK_AREA = "screen.ask_area"     # ask the user to select a region
    UPDATE_STATUS = "update.status"
    CLIENT_LOG = "log"

    # transport
    CLIENT_CONNECTED = "transport.client_connected"
    CLIENT_DISCONNECTED = "transport.client_disconnected"
    CLIENT_MESSAGE = "transport.client_message"


# Assistant-facing UI states (shared with the frontend sphere).
class AssistantState:
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    EXECUTING = "EXECUTING"
    ERROR = "ERROR"

    ALL = (IDLE, LISTENING, THINKING, SPEAKING, EXECUTING, ERROR)
