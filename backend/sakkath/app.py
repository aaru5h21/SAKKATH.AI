"""Composition root: builds every module and wires them through the event bus.

This is the *only* place that knows about all modules. Everything else talks
through :class:`sakkath.events.bus.EventBus` or narrow façades.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import signal
from pathlib import Path
from typing import Any

from sakkath.agent.orchestrator import Orchestrator
from sakkath.config import (
    RUNTIME_SETTINGS_PATH,
    Settings,
    redact,
    save_runtime_settings,
)
from sakkath.desktop.area import read_region
from sakkath.desktop.capture import CaptureGuard, apply_exclusion
from sakkath.desktop.hotkeys import GlobalHotkeys
from sakkath.desktop.overlay import DesktopOverlay
from sakkath.desktop.uia import UIAReader
from sakkath.desktop.walkthrough import register_walkthrough_tools
from sakkath.errors import SakkathError, NotConfiguredError
from sakkath.events.bus import EventBus
from sakkath.events.types import AssistantState, Topics
from sakkath.llm import build_provider
from sakkath.llm.auth import ProviderAuth
from sakkath.logging_setup import get_logger, set_client_log_sink
from sakkath.memory import MemoryManager, MemoryPolicy, SQLiteMemoryStore
from sakkath.memory.tools import register_memory_tools
from sakkath.reminders import ReminderManager, ReminderScheduler, ReminderStore
from sakkath.reminders.tools import register_reminder_tools
from sakkath.system import autostart, updates
from sakkath.system.tray import TrayIcon
from sakkath.tools import ToolExecutor, ToolRegistry
from sakkath.tools.builtin import register_builtin_tools
from sakkath.transport.server import WSServer
from sakkath.vision import GestureController
from sakkath.visuals import VisualPresenter, register_visual_tools
from sakkath.voice import VoicePipeline

log = get_logger("app")


_SETTING_SPECS: dict[str, tuple[str, Any]] = {
    "llm.base_url": ("str", None),
    "llm.model": ("str", None),
    "security.auto_confirm_below_risk": ("int", (0, 100)),
    "voice.enabled": ("bool", None),
    "voice.stt_provider": ("choice", {"openai_whisper", "faster_whisper", "openai_compat"}),
    "voice.stt_model": ("str", None),
    "voice.faster_whisper_model": ("str", None),
    "voice.faster_whisper_device": ("str", None),
    "voice.faster_whisper_compute_type": ("str", None),
    "voice.tts_provider": ("choice", {"pyttsx3", "edge_tts", "fish_audio", "gemini_tts", "elevenlabs"}),
    "voice.tts_voice": ("str", None),
    "voice.tts_rate": ("str", None),
    "voice.fish_audio_reference_id": ("str", None),
    "voice.gemini_tts_voice": ("str", None),
    "voice.wake_words": ("str_list", (1, 12)),
    "voice.require_wake_word": ("bool", None),
    "voice.stt_language": ("text", None),
    "memory.store_sensitive": ("bool", None),
    "memory.retention_days": ("int", (1, 3650)),
    "reminders.announce": ("bool", None),
    "ui.companion.enabled": ("bool", None),
    "ui.companion.character": ("choice", {"orb", "reticle", "hex"}),
    "ui.companion.size": ("choice", {"small", "medium", "large"}),
    "ui.companion.offset_px": ("int", (0, 160)),
    "ui.exclude_from_capture": ("bool", None),
    "ui.area_selection_mode": ("choice", {"rectangle", "freehand"}),
    "ui.launch_at_login": ("bool", None),
    "ui.auto_update": ("bool", None),
    "ui.tray.enabled": ("bool", None),
    "ui.hotkeys.enabled": ("bool", None),
    "ui.hotkeys.push_to_talk": ("str", None),
    "ui.hotkeys.ask_area": ("str", None),
    "ui.hotkeys.quick_ask": ("str", None),
    "ui.hotkeys.toggle_interface": ("str", None),
    "ui.hotkeys.stop": ("str", None),
    "ui.hotkeys.toggle_companion": ("str", None),
    "ui.language": ("str", None),
    "ui.low_power": ("bool", None),
    "ui.reduce_motion": ("bool", None),
    "ui.sound_cues": ("bool", None),
    "ui.briefing.enabled": ("bool", None),
    "ui.briefing.time": ("str", None),
    "ui.briefing.read_aloud": ("bool", None),
    "ui.briefing.quiet_hours": ("text", None),
    "ui.briefing.autoplay": ("bool", None),
    "ui.briefing.last_played": ("text", None),
    "ui.notify_digest.enabled": ("bool", None),
    "ui.notify_digest.channel": ("choice", {"email", "whatsapp"}),
    "ui.notify_digest.time": ("str", None),
    "ui.team.name": ("str", None),
    "ui.team.workspace": ("text", None),
}

_RESTART_PREFIXES = ("llm.", "voice.", "ui.tray.", "ui.hotkeys.")
_LIVE_VOICE_SETTINGS = {
    "voice.wake_words",
    "voice.require_wake_word",
    "voice.stt_language",
}


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cursor = target
    for part in parts[:-1]:
        nested = cursor.get(part)
        if not isinstance(nested, dict):
            nested = {}
            cursor[part] = nested
        cursor = nested
    cursor[parts[-1]] = value


def _get_path(source: dict[str, Any], path: str) -> Any:
    cursor: Any = source
    for part in path.split("."):
        cursor = cursor[part]
    return cursor


def _validate_setting(path: str, value: Any, spec: tuple[str, Any]) -> None:
    kind, extra = spec
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{path} must be a boolean")
        return
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{path} must be an integer")
        low, high = extra
        if not low <= value <= high:
            raise ValueError(f"{path} must be between {low} and {high}")
        return
    if kind == "str":
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{path} must be a non-empty string")
        if len(value) > 500:
            raise ValueError(f"{path} is too long")
        return
    if kind == "text":
        if not isinstance(value, str) or len(value) > 500:
            raise ValueError(f"{path} must be a string of at most 500 characters")
        return
    if kind == "str_list":
        low, high = extra
        if not isinstance(value, list) or not low <= len(value) <= high:
            raise ValueError(f"{path} must be a list of {low} to {high} items")
        for item in value:
            if not isinstance(item, str) or not item.strip() or len(item) > 80:
                raise ValueError(f"{path} items must be non-empty strings of at most 80 characters")
        return
    if kind == "choice":
        if not isinstance(value, str) or value not in extra:
            raise ValueError(f"{path} must be one of: {', '.join(sorted(extra))}")
        return
    raise ValueError(f"{path} has an unsupported type")


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    if isinstance(value, (int, float)) and value in {0, 1}:
        return bool(value)
    return default


class SakkathApp:
    """Owns the lifecycle of every subsystem."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.bus = EventBus()
        self.server = WSServer(settings, self.bus)
        self.server.app = self
        self.registry = ToolRegistry()
        self.executor: ToolExecutor | None = None
        self.memory: MemoryManager | None = None
        self.reminders: ReminderManager | None = None
        self.reminder_scheduler: ReminderScheduler | None = None
        self.llm: Any = None
        self.visuals = VisualPresenter(self.bus)
        self.voice: VoicePipeline | None = None
        self.gestures: GestureController | None = None
        self.orchestrator: Orchestrator | None = None
        self.overlay = DesktopOverlay()
        self.uia = UIAReader()
        self.hotkeys = GlobalHotkeys(settings, self.bus)
        self.capture = CaptureGuard()
        self.tray = TrayIcon(self.bus)
        self.auth = ProviderAuth(settings)
        self._shutdown = asyncio.Event()
        self._started = False
        self._warmup: list[asyncio.Task[Any]] = []
        self._area_lock = asyncio.Lock()
        self._companion = {
            "enabled": bool(settings.ui.companion.enabled),
            "character": settings.ui.companion.character,
            "size": settings.ui.companion.size,
            "offset_px": settings.ui.companion.offset_px,
        }
        self._auto_update_task: asyncio.Task[Any] | None = None

    # ------------------------------------------------------------------ build
    async def start(self) -> None:
        set_client_log_sink(
            lambda payload: self.bus.publish_soon(
                Topics.CLIENT_LOG, payload, source="logging"))
        log.info("starting SAKKATH", extra={"config": redact(self.settings)})

        # 0. workspace ---------------------------------------------------
        # Tools such as open_application use this as their working directory;
        # create it up front so a fresh install does not fail to launch apps.
        workspace = Path(self.settings.security.workspace_root).expanduser()
        try:
            workspace.mkdir(parents=True, exist_ok=True)
            self.settings.security.workspace_root = str(workspace)
        except OSError as exc:
            log.warning("could not create workspace",
                        extra={"path": str(workspace), "error": str(exc)})

        # 0.5 desktop services -------------------------------------------
        self.uia.start()
        self.overlay.start()
        if self._companion["enabled"] and self.overlay.available:
            try:
                self.overlay.configure_companion(**self._companion)
            except Exception:
                log.warning("could not show desktop companion", exc_info=True)

        # 1. tools -------------------------------------------------------
        register_builtin_tools(self.registry, self.settings)
        register_visual_tools(self.registry, self.visuals)
        register_walkthrough_tools(self.registry, self.overlay, self.uia)
        self.executor = ToolExecutor(
            self.registry, self.bus, self.settings,
            overlay=self.overlay, uia=self.uia,
        )

        # 2. memory ------------------------------------------------------
        store = SQLiteMemoryStore(self.settings.memory.path)
        policy = MemoryPolicy(store_sensitive=self.settings.memory.store_sensitive)
        self.memory = MemoryManager(store, policy, self.settings, self.bus)
        await self.memory.startup()
        register_memory_tools(self.registry, self.memory)
        self.server.tool_executor = self.executor     # read-only HUD telemetry
        self.server.tool_registry = self.registry

        # 2.5 reminders --------------------------------------------------
        if self.settings.reminders.enabled:
            reminder_store = ReminderStore(self.settings.reminders.path)
            self.reminders = ReminderManager(
                reminder_store, self.bus, self.settings.reminders)
            await self.reminders.startup()
            register_reminder_tools(self.registry, self.reminders)
            self.server.reminders = self.reminders
            self.reminder_scheduler = ReminderScheduler(
                self.reminders, self.settings.reminders.check_interval_s)

        # 3. LLM ---------------------------------------------------------
        self.llm = build_provider(self.settings, self.bus)
        try:
            await self.llm.start()
        except NotConfiguredError as exc:
            # Not fatal: the app still serves the UI and reports the problem
            # per request instead of pretending a model is connected.
            log.warning("LLM not configured", extra={"reason": exc.message})

        # 4. voice + vision (both optional, both self-reporting) ----------
        self.voice = VoicePipeline(self.settings, self.bus)
        await self.voice.start()
        self.gestures = GestureController(self.settings, self.bus)
        await self.gestures.start()

        # Only warm models for subsystems enabled at startup: a disabled voice
        # or vision pipeline (the default, and what --no-voice/--no-vision
        # request) must not download or load Whisper/MediaPipe in the
        # background. Best-effort; preload() short-circuits if already loaded.
        self._warmup = []
        if self.settings.voice.enabled:
            self._warmup.append(
                asyncio.create_task(self.voice.preload(), name="voice-preload"))
        if self.settings.vision.enabled:
            self._warmup.append(
                asyncio.create_task(self.gestures.preload(), name="vision-preload"))

        # 5. orchestrator -------------------------------------------------
        self.orchestrator = Orchestrator(
            self.settings, self.bus, self.llm, self.memory,
            self.executor, self.registry, self.voice, self.reminders,
        )
        await self.orchestrator.start()

        # 5.5 reminders scheduler ---------------------------------------
        # Start the scheduler only once the orchestrator is subscribed to
        # reminder.fired, otherwise a reminder due during startup could fire
        # into the void.
        if self.reminder_scheduler is not None:
            await self.reminder_scheduler.start()

        # 6. transport ---------------------------------------------------
        await self.server.start()

        # 7. shutdown hooks ---------------------------------------------
        self.bus.subscribe(Topics.SYSTEM_SHUTDOWN, self._on_shutdown_event,
                           source="app")
        self.bus.subscribe(Topics.VOICE_TOGGLE, self._on_voice_toggle,
                           source="app")
        self.bus.subscribe(Topics.VISION_TOGGLE, self._on_vision_toggle,
                           source="app")
        self.bus.subscribe(Topics.SCREEN_ASK_AREA, self._on_screen_area,
                           source="app")
        self.bus.subscribe(Topics.UI_QUICK_ASK, self._on_quick_ask,
                           source="app")
        self.bus.subscribe(Topics.UI_COMPANION, self._on_companion,
                           source="app")
        self.bus.subscribe(Topics.UI_ANNOTATE, self._on_annotate,
                           source="app")
        self.bus.subscribe(Topics.VOICE_PTT, self._on_voice_ptt,
                           source="app")
        self._install_signal_handlers()

        # 6.5 desktop integrations ---------------------------------------
        self.hotkeys.start()
        self.capture.start(self.settings.ui.exclude_from_capture)
        if self.settings.ui.tray.enabled:
            self.tray.start()
        if self.settings.ui.launch_at_login and not autostart.is_enabled():
            result = autostart.set_enabled(True)
            if not result.get("ok"):
                log.warning("could not enable launch at login",
                            extra={"error": result.get("error")})
        if self.settings.ui.auto_update:
            self._auto_update_task = asyncio.create_task(
                self._check_updates(), name="auto-update-check")

        reminder_count = 0
        if self.reminders is not None:
            try:
                reminder_count = await self.reminders.store.active_count()
            except Exception:  # pragma: no cover - telemetry only
                log.warning("could not count reminders", exc_info=True)
        startup = {
            "tools": self.registry.summary(),
            "voice": self.voice.available,
            "vision": self.gestures.available,
            "llm": self.llm.describe(),
            "port": self.settings.server.port,
            "reminders": {"enabled": self.reminders is not None,
                          "active": reminder_count},
            "desktop": {
                "overlay": self.overlay.available,
                "uia": self.uia.available,
                "hotkeys": self.hotkeys.available,
                "tray": self.tray.available,
                "capture_exclusion": self.capture.enabled,
                "companion": dict(self._companion),
            },
        }
        self.server.runtime_info.update({
            "voice": {"state": "idle" if self.voice.available else "stopped",
                      "available": self.voice.available},
            "vision": {"state": "running" if self.gestures.available else "stopped",
                       "available": self.gestures.available},
            "llm": startup["llm"],
            "port": startup["port"],
            "reminders": startup["reminders"],
            "desktop": startup["desktop"],
        })
        await self.bus.publish(Topics.SYSTEM_STARTUP, startup, source="app")
        try:
            await asyncio.sleep(1.5)
            await self.bus.publish(Topics.ASSISTANT_TRANSCRIPT, {
                "role": "assistant",
                "text": "SAKKATH online. All systems nominal. How may I be of service, Sir?",
                "final": True,
            }, source="app")
        except Exception:
            pass
        self._started = True
        log.info("SAKKATH ready", extra={
            "port": self.settings.server.port,
            "tools": len(self.registry),
            "voice_enabled": self.voice.available,
            "vision_enabled": self.gestures.available,
        })

    # ---------------------------------------------------------------- shutdown
    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()

        def _handle(name: str) -> None:
            try:
                loop.call_soon_threadsafe(self.request_shutdown, name)
            except RuntimeError:  # pragma: no cover - loop already closed
                pass

        for sig in (signal.SIGINT, signal.SIGTERM):
            name = f"signal {sig.name}"
            try:
                loop.add_signal_handler(sig, _handle, name)
            except (NotImplementedError, RuntimeError):  # pragma: no cover - Windows
                try:
                    signal.signal(sig, lambda _s, _f, _n=name: _handle(_n))
                except (ValueError, OSError):
                    pass

    def request_shutdown(self, reason: str = "unknown") -> None:
        if not self._shutdown.is_set():
            log.info("shutdown requested", extra={"reason": reason})
            self._shutdown.set()

    async def _on_shutdown_event(self, event: Any) -> None:
        self.request_shutdown(str(event.data.get("reason", "bus")))

    async def _on_voice_toggle(self, event: Any) -> None:
        """Runtime enable/disable of the voice pipeline from the HUD."""
        if self.voice is None:
            return
        want_on = _coerce_bool(event.data.get("on"), True)
        if want_on:
            # Arming the mic = push-to-talk: the next utterance is accepted
            # even if the wake word isn't heard (the main thing that made the
            # voice path feel dead on noisy mics).
            self.settings.voice.enabled = True
            if not self.voice.available:
                # STT/TTS models can take a long time to load cold; tell the
                # HUD immediately so the button reflects the in-progress state.
                await self.bus.publish(Topics.VOICE_STATE,
                                       {"state": "STARTING", "available": False},
                                       source="app")
                await self.voice.start()
            if not self.voice.available:
                await self.bus.publish(Topics.VOICE_STATE, {
                    "state": "error", "available": False,
                    "reason": self.voice.unavailable_reason or "voice unavailable",
                }, source="app")
                return
            self.voice.open_conversation()
        elif not want_on and (self.voice.available or self.voice._running):
            await self.voice.stop()
        await self.bus.publish(Topics.VOICE_STATE,
                               {"state": "IDLE", "available": self.voice.available},
                               source="app")

    async def _on_vision_toggle(self, event: Any) -> None:
        """Runtime enable/disable of camera + hand tracking from the HUD."""
        if self.gestures is None:
            return
        want_on = _coerce_bool(event.data.get("on"), True)
        if want_on:
            self.settings.vision.enabled = True
            if not self.gestures.available:
                # Camera + model load can take many seconds cold; give the HUD
                # immediate feedback that the request was accepted.
                await self.bus.publish(Topics.CAMERA_STATE,
                                       {"state": "starting", "available": False},
                                       source="app")
                await self.gestures.start()
            if not self.gestures.available:
                await self.bus.publish(Topics.CAMERA_STATE, {
                    "state": "error", "available": False,
                    "reason": self.gestures.unavailable_reason or "camera unavailable",
                }, source="app")
                return
        elif self.gestures.available or self.gestures._running:
            await self.gestures.stop()
        await self.bus.publish(Topics.CAMERA_STATE,
                               {"state": "running" if self.gestures.available
                                else "stopped",
                                "available": self.gestures.available},
                               source="app")

    # ------------------------------------------------------ desktop features
    async def _on_voice_ptt(self, event: Any) -> None:
        if not _coerce_bool(event.data.get("active"), False):
            return
        if self.voice is None:
            return
        self.settings.voice.enabled = True
        if not self.voice.available:
            await self.voice.start()
        if self.voice.available:
            self.voice.open_conversation(30.0)
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Listening (push-to-talk)", "kind": "info"},
                source="app",
            )

    async def _on_screen_area(self, event: Any) -> None:
        if self._area_lock.locked():
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Area selection already active", "kind": "info"},
                source="app",
            )
            return
        if not self.overlay.available:
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Area selection is unavailable on this system",
                 "kind": "error"},
                source="app",
            )
            return
        async with self._area_lock:
            mode = str(event.data.get("mode")
                       or self.settings.ui.area_selection_mode)
            region = await asyncio.to_thread(
                self.overlay.select_region, mode, 60.0)
            if region is None:
                await self.bus.publish(
                    Topics.UI_TOAST,
                    {"text": "Area selection cancelled", "kind": "info"},
                    source="app",
                )
                return
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Reading selected area...", "kind": "info"},
                source="app",
            )
            result = await read_region(
                self.settings, region, self.uia, max_chars=6000)
            if not result.get("ok"):
                await self.bus.publish(
                    Topics.UI_TOAST,
                    {"text": f"Could not read area: {result.get('error', 'unknown error')}",
                     "kind": "error"},
                    source="app",
                )
                return
            text = str(result.get("text", "")).strip()
            elements = result.get("uia_elements") or []
            context_lines = []
            if text:
                context_lines.append(text)
            if elements:
                names = [str(item.get("name", "")).strip() for item in elements]
                context_lines.append(
                    "UI controls in the area: "
                    + ", ".join(name for name in names if name))
            context = "\n\n".join(context_lines).strip()
            if not context:
                await self.bus.publish(
                    Topics.UI_TOAST,
                    {"text": "No readable text found in the selected area",
                     "kind": "info"},
                    source="app",
                )
                return
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Area captured", "kind": "ok"},
                source="app",
            )
            self.bus.publish_soon(
                Topics.CHAT_REQUEST,
                {
                    "text": (
                        "The user selected this screen area and wants you to "
                        "explain or act on it. Selected region:\n\n"
                        f"{context[:6500]}"
                    ),
                    "source": "screen_area",
                },
                source="app",
            )

    async def _on_quick_ask(self, event: Any) -> None:
        if not self.overlay.available:
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "Quick ask needs the desktop overlay (tkinter)",
                 "kind": "error"},
                source="app",
            )
            return
        text = await asyncio.to_thread(
            self.overlay.ask_prompt, "Ask SAKKATH", 75.0)
        text = str(text or "").strip()
        if not text:
            return
        await self.bus.publish(
            Topics.UI_TOAST,
            {"text": "Quick ask sent", "kind": "ok"},
            source="app",
        )
        self.bus.publish_soon(
            Topics.CHAT_REQUEST,
            {"text": text, "source": "quick_ask"},
            source="app",
        )

    async def _on_companion(self, event: Any) -> None:
        if event.source == "app":
            return
        action = str(event.data.get("action", "configure")).lower()
        if action == "toggle":
            self._companion["enabled"] = not self._companion["enabled"]
        else:
            if "enabled" in event.data:
                self._companion["enabled"] = _coerce_bool(
                    event.data.get("enabled"), self._companion["enabled"])
            if "character" in event.data:
                character = str(event.data.get("character", "")).lower()
                if character in {"orb", "reticle", "hex"}:
                    self._companion["character"] = character
            if "size" in event.data:
                size = str(event.data.get("size", "")).lower()
                if size in {"small", "medium", "large"}:
                    self._companion["size"] = size
            if "offset_px" in event.data:
                try:
                    offset = int(event.data.get("offset_px"))
                except (TypeError, ValueError):
                    offset = self._companion["offset_px"]
                self._companion["offset_px"] = max(0, min(offset, 160))
        self.settings.ui.companion.enabled = self._companion["enabled"]
        self.settings.ui.companion.character = self._companion["character"]
        self.settings.ui.companion.size = self._companion["size"]
        self.settings.ui.companion.offset_px = self._companion["offset_px"]
        if self.overlay.available:
            try:
                await asyncio.to_thread(
                    self.overlay.configure_companion, **self._companion)
            except Exception:
                log.warning("could not configure companion", exc_info=True)
        await self.bus.publish(
            Topics.UI_COMPANION,
            {**self._companion, "action": "state",
             "overlay_available": self.overlay.available},
            source="app",
        )

    async def _on_annotate(self, event: Any) -> None:
        shapes = event.data.get("shapes")
        if not isinstance(shapes, list) or not shapes:
            return
        try:
            ttl_s = float(event.data.get("ttl_s", 8.0))
        except (TypeError, ValueError):
            ttl_s = 8.0
        if not self.overlay.available:
            return
        try:
            await asyncio.to_thread(
                self.overlay.annotate, shapes, max(1.0, min(ttl_s, 120.0)))
        except Exception:
            log.warning("could not draw annotations", exc_info=True)

    async def _check_updates(self) -> None:
        await asyncio.sleep(5.0)
        result = await asyncio.to_thread(updates.check, True)
        await self.bus.publish(
            Topics.UPDATE_STATUS,
            {"action": "checked", **result},
            source="app",
        )
        if result.get("update_available"):
            await self.bus.publish(
                Topics.UI_TOAST,
                {"text": "A Sakkath update is available", "kind": "info"},
                source="app",
            )

    # ---------------------------------------------------------- settings API
    def settings_snapshot(self) -> dict[str, Any]:
        return {
            "settings": redact(self.settings),
            "desktop": {
                "overlay": self.overlay.available,
                "overlay_reason": self.overlay.unavailable_reason,
                "uia": self.uia.available,
                "uia_reason": self.uia.unavailable_reason,
                "hotkeys": self.hotkeys.available,
                "hotkeys_reason": self.hotkeys.unavailable_reason,
                "hotkey_bindings": dict(self.hotkeys.bindings),
                "tray": self.tray.available,
                "tray_reason": self.tray.unavailable_reason,
                "capture_exclusion": self.capture.enabled,
                "companion": dict(self._companion),
            },
            "autostart": {
                "enabled": autostart.is_enabled(),
                "command": autostart.command_preview(),
            },
            "updates": {"available": updates.available()},
        }

    def apply_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise ValueError("changes must be a non-empty object")
        if len(changes) > 40:
            raise ValueError("too many settings in one update")
        validated: dict[str, Any] = {}
        restart: set[str] = set()
        for path, value in changes.items():
            spec = _SETTING_SPECS.get(str(path))
            if spec is None:
                raise ValueError(f"setting is not editable: {path}")
            _validate_setting(str(path), value, spec)
            validated[str(path)] = value
            parts = str(path).split(".")
            if (str(path).startswith(_RESTART_PREFIXES)
                    and str(path) not in _LIVE_VOICE_SETTINGS):
                if parts[0] == "ui" and len(parts) > 1:
                    restart.add(f"ui.{parts[1]}")
                else:
                    restart.add(parts[0])

        candidate = self.settings.model_dump()
        for path, value in validated.items():
            _set_path(candidate, path, value)
        try:
            updated = Settings.model_validate(candidate)
        except Exception as exc:
            raise ValueError(f"invalid settings: {exc}") from exc

        # Swap atomically so readers don't observe a mixed old/new config.
        self.settings = updated
        for name in ("orchestrator", "memory", "voice", "reminders",
                     "server", "executor", "hotkeys"):
            component = getattr(self, name, None)
            if component is not None:
                component.settings = updated

        if {"voice.wake_words", "voice.require_wake_word"} & validated.keys():
            wake = getattr(self.voice, "wake", None) if self.voice else None
            if wake is not None:
                wake.wake_words = [
                    word.strip().lower()
                    for word in self.settings.voice.wake_words
                    if word.strip()
                ]
                wake.enabled = self.settings.voice.require_wake_word
        if "memory.store_sensitive" in validated and self.memory is not None:
            self.memory.policy.store_sensitive = self.settings.memory.store_sensitive

        try:
            stored = (json.loads(RUNTIME_SETTINGS_PATH.read_text(encoding="utf-8"))
                      if RUNTIME_SETTINGS_PATH.exists() else {})
            if not isinstance(stored, dict):
                stored = {}
        except (OSError, json.JSONDecodeError):
            stored = {}
        for path, value in validated.items():
            _set_path(stored, path, value)
        save_runtime_settings(stored, RUNTIME_SETTINGS_PATH)

        if any(path.startswith("ui.companion.") for path in validated):
            self._companion.update({
                "enabled": self.settings.ui.companion.enabled,
                "character": self.settings.ui.companion.character,
                "size": self.settings.ui.companion.size,
                "offset_px": self.settings.ui.companion.offset_px,
            })
            if self.overlay.available:
                try:
                    self.overlay.configure_companion(**self._companion)
                except Exception:
                    log.warning("could not apply companion settings", exc_info=True)
        if "ui.exclude_from_capture" in validated:
            self.capture.set_enabled(self.settings.ui.exclude_from_capture)
            if self.settings.ui.exclude_from_capture:
                apply_exclusion(("SAKKATH",), True)
        if "ui.launch_at_login" in validated:
            outcome = autostart.set_enabled(self.settings.ui.launch_at_login)
            if not outcome.get("ok"):
                log.warning("could not update autostart",
                            extra={"error": outcome.get("error")})
        return {
            "ok": True,
            "applied": sorted(validated),
            "restart_required": sorted(restart),
        }

    async def wait(self) -> None:
        await self._shutdown.wait()

    async def stop(self) -> None:
        """Ordered, graceful teardown �?" every step is best-effort."""
        log.info("shutting down")
        self._started = False
        set_client_log_sink(None)
        for task in self._warmup:
            task.cancel()
        self._warmup.clear()
        if self._auto_update_task is not None:
            self._auto_update_task.cancel()
            self._auto_update_task = None
        try:
            await self.bus.publish(Topics.ASSISTANT_STATE,
                                   {"state": AssistantState.IDLE}, source="app")
        except Exception:  # pragma: no cover
            pass

        steps: list[tuple[str, Any]] = [
            ("server", self.server.stop),
            ("reminder_scheduler", (self.reminder_scheduler.stop
                                    if self.reminder_scheduler else None)),
            ("hotkeys", self.hotkeys.stop),
            ("tray", self.tray.stop),
            ("capture_guard", self.capture.stop),
            ("voice", self.voice.dispose if self.voice else None),
            ("gestures", self.gestures.stop if self.gestures else None),
            ("orchestrator", self.orchestrator.stop if self.orchestrator else None),
            ("overlay", self.overlay.stop),
            ("llm", self.llm.close if self.llm else None),
            ("executor", self.executor.close if self.executor else None),
            ("reminders", self.reminders.shutdown if self.reminders else None),
            ("memory", self.memory.shutdown if self.memory else None),
        ]
        for name, step in steps:
            if step is None:
                continue
            try:
                outcome = step()
                if inspect.isawaitable(outcome):
                    await outcome
            except Exception:  # noqa: BLE001 - teardown must continue
                log.error(f"error while stopping {name}", exc_info=True)
        self._started = False
        log.info("shutdown complete")


def frontend_available(settings: Settings) -> bool:
    root = Path(settings.server.frontend_dir)
    return (root / "index.html").is_file()
