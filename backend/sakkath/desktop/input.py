"""Mouse state helpers used by guided walkthroughs."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from typing import Any

from sakkath.system import desktop

IS_WINDOWS = sys.platform == "win32"


def left_button_down() -> bool:
    if IS_WINDOWS:
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return False
    return _pynput_state().pressed


class _PynputState:
    def __init__(self) -> None:
        self.pressed = False
        self.position = (0, 0)
        self.listener: Any = None

    def start(self) -> None:
        from pynput import mouse

        def on_click(_x: int, _y: int, button: Any, pressed: bool) -> None:
            if button == mouse.Button.left:
                self.pressed = pressed

        def on_move(x: int, y: int) -> None:
            self.position = (int(x), int(y))

        self.listener = mouse.Listener(on_click=on_click, on_move=on_move)
        self.listener.daemon = True
        self.listener.start()

    def stop(self) -> None:
        if self.listener is not None:
            try:
                self.listener.stop()
            except Exception:
                pass
            self.listener = None


_STATE: _PynputState | None = None
_STATE_LOCK = threading.Lock()


def _pynput_state() -> _PynputState:
    global _STATE
    with _STATE_LOCK:
        if _STATE is None:
            _STATE = _PynputState()
            try:
                _STATE.start()
            except Exception:
                pass
    return _STATE


def inside(rect: dict[str, Any], x: int, y: int) -> bool:
    left = float(rect.get("x", 0))
    top = float(rect.get("y", 0))
    width = float(rect.get("width", 0))
    height = float(rect.get("height", 0))
    return left <= x <= left + width and top <= y <= top + height


def wait_for_click(rect: dict[str, Any], timeout_s: float = 40.0,
                   cancel: threading.Event | None = None) -> dict[str, Any] | None:
    deadline = time.monotonic() + max(1.0, timeout_s)
    was_down = left_button_down()
    while time.monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            return None
        down = left_button_down()
        try:
            x, y = desktop.position()
        except Exception:
            x, y = 0, 0
        if down and not was_down and inside(rect, x, y):
            return {"x": x, "y": y, "rect": rect}
        was_down = down
        time.sleep(0.02)
    return None
