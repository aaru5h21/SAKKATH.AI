"""Global shortcuts for push-to-talk, area selection, stop and HUD toggles."""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Any, Callable

from sakkath.config import Settings
from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.logging_setup import get_logger

log = get_logger("desktop.hotkeys")

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008

_MODIFIERS = {
    "ctrl": _MOD_CONTROL, "control": _MOD_CONTROL,
    "alt": _MOD_ALT, "shift": _MOD_SHIFT,
    "win": _MOD_WIN, "windows": _MOD_WIN, "super": _MOD_WIN, "cmd": _MOD_WIN,
}
_VK = {
    "space": 0x20, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
}
for _index in range(1, 25):
    _VK[f"f{_index}"] = 0x6F + _index


def _parse(binding: str) -> tuple[int, int]:
    parts = [part.strip().lower() for part in str(binding).split("+") if part.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    modifiers = 0
    key = ""
    for part in parts:
        if part in _MODIFIERS:
            modifiers |= _MODIFIERS[part]
        else:
            key = part
    if not key:
        raise ValueError(f"no key in hotkey {binding!r}")
    if len(key) == 1 and (key.isalnum() or key in "`-=[]\\;',./"):
        vk = ord(key.upper()) if key.isalnum() else int(
            ctypes.windll.user32.VkKeyScanW(key)) & 0xFF
    else:
        vk = _VK.get(key)
    if not vk:
        raise ValueError(f"unsupported key {key!r}")
    return modifiers, int(vk)


def _pynput_binding(binding: str) -> str:
    parts = [part.strip().lower() for part in str(binding).split("+") if part.strip()]
    aliases = {"ctrl": "<ctrl>", "control": "<ctrl>", "alt": "<alt>",
               "shift": "<shift>", "win": "<cmd>", "windows": "<cmd>",
               "super": "<cmd>", "cmd": "<cmd>"}
    return "+".join(aliases.get(part, part) for part in parts)


class GlobalHotkeys:
    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self.settings = settings
        self.bus = bus
        self.available = False
        self.unavailable_reason: str | None = None
        self.bindings: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._listener: Any = None
        self._stop = threading.Event()
        self._ids: dict[int, str] = {}

    def start(self) -> None:
        cfg = self.settings.ui.hotkeys
        if not cfg.enabled:
            self.unavailable_reason = "ui.hotkeys.enabled = false"
            return
        self.bindings = {
            "push_to_talk": cfg.push_to_talk,
            "ask_area": cfg.ask_area,
            "quick_ask": cfg.quick_ask,
            "toggle_interface": cfg.toggle_interface,
            "stop": cfg.stop,
            "toggle_companion": cfg.toggle_companion,
        }
        if sys.platform == "win32":
            self._start_windows()
        else:
            self._start_pynput()

    def _start_windows(self) -> None:
        self._thread = threading.Thread(target=self._windows_loop, name="global-hotkeys",
                                        daemon=True)
        self._thread.start()

    def _windows_loop(self) -> None:
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int,
                                          wintypes.UINT, wintypes.UINT)
        user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                       wintypes.UINT, wintypes.UINT)
        user32.GetMessageW.restype = wintypes.BOOL
        user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        user32.GetAsyncKeyState.restype = ctypes.c_short
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._thread_id = int(kernel32.GetCurrentThreadId())

        registered: dict[str, tuple[int, int]] = {}
        for index, (action, binding) in enumerate(self.bindings.items(), start=1):
            if not binding:
                continue
            try:
                modifiers, vk = _parse(binding)
            except ValueError as exc:
                log.warning("invalid hotkey", extra={"action": action,
                                                     "binding": binding,
                                                     "error": str(exc)})
                continue
            if not user32.RegisterHotKey(None, index, modifiers, vk):
                error = ctypes.get_last_error()
                log.warning("hotkey already in use", extra={"action": action,
                                                            "binding": binding,
                                                            "error": error})
                continue
            self._ids[index] = action
            registered[action] = (modifiers, vk)
        if not self._ids:
            self.unavailable_reason = "no hotkeys could be registered"
            return
        self.available = True
        log.info("global hotkeys ready", extra={"count": len(self._ids)})
        message = wintypes.MSG()
        while not self._stop.is_set():
            result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result <= 0:
                break
            if message.message == _WM_HOTKEY:
                action = self._ids.get(int(message.wParam))
                if action:
                    self._fire(action)
                    if action == "push_to_talk" and action in registered:
                        vk = registered[action][1]
                        threading.Thread(target=self._watch_ptt, args=(user32, vk),
                                         name="ptt-release", daemon=True).start()
        for index in list(self._ids):
            try:
                user32.UnregisterHotKey(None, index)
            except Exception:
                pass
        self._ids.clear()
        self.available = False

    def _watch_ptt(self, user32: Any, vk: int) -> None:
        while not self._stop.is_set():
            if not (int(user32.GetAsyncKeyState(vk)) & 0x8000):
                self.bus.publish_soon(Topics.VOICE_PTT, {"active": False},
                                      source="hotkeys")
                return
            threading.Event().wait(0.03)

    def _start_pynput(self) -> None:
        try:
            from pynput import keyboard
        except Exception as exc:
            self.unavailable_reason = (
                f"global hotkeys need pynput on this platform ({exc})")
            return
        mapping = {}
        for action, binding in self.bindings.items():
            if not binding:
                continue
            try:
                mapping[_pynput_binding(binding)] = (
                    lambda name=action: self._fire(name))
            except Exception:
                continue
        if not mapping:
            self.unavailable_reason = "no hotkeys could be registered"
            return
        try:
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.start()
            self.available = True
            log.info("global hotkeys ready", extra={"backend": "pynput",
                                                   "count": len(mapping)})
        except Exception as exc:
            self.unavailable_reason = f"pynput hotkeys failed: {exc}"

    def _fire(self, action: str) -> None:
        if action == "push_to_talk":
            self.bus.publish_soon(Topics.VOICE_PTT, {"active": True}, source="hotkeys")
        elif action == "ask_area":
            self.bus.publish_soon(Topics.SCREEN_ASK_AREA, {"source": "hotkey"},
                                  source="hotkeys")
        elif action == "quick_ask":
            self.bus.publish_soon(Topics.UI_QUICK_ASK, {"source": "hotkey"},
                                  source="hotkeys")
        elif action == "toggle_interface":
            self.bus.publish_soon(Topics.UI_TOGGLE_VISIBLE, {"source": "hotkey"},
                                  source="hotkeys")
        elif action == "stop":
            self.bus.publish_soon(Topics.ASSISTANT_STOP, {"source": "hotkey"},
                                  source="hotkeys")
        elif action == "toggle_companion":
            self.bus.publish_soon(Topics.UI_COMPANION,
                                  {"action": "toggle", "source": "hotkey"},
                                  source="hotkeys")

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id is not None and sys.platform == "win32":
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.available = False
