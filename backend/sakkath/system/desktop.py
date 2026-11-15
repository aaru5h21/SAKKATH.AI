"""Low-level mouse/keyboard control.

On Windows this uses ``SendInput`` directly through ``ctypes`` so no third-party
package is required and no shell is ever involved. Other platforms fall back to
``pyautogui`` if it happens to be installed.

Everything here is synchronous and blocking; callers run it via
``asyncio.to_thread``. Coordinates are physical screen pixels (the process is
made DPI-aware on first use so they line up with screenshots).
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Iterable

from sakkath.errors import NotConfiguredError

IS_WINDOWS = sys.platform == "win32"

_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x0100

_WHEEL_DELTA = 120

_VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "pause": 0x13,
    "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B, "cmd": 0x5B, "meta": 0x5B,
    "apps": 0x5D, "menu": 0x5D, "printscreen": 0x2C, "prtsc": 0x2C,
    "numlock": 0x90, "scrolllock": 0x91,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}

_BUTTONS = {
    "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
    "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
    "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
}

_DPI_READY = False
_WIN: dict[str, object] = {}


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long), ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong), ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _win():
    if not IS_WINDOWS:
        raise NotConfiguredError("desktop control is only implemented on Windows")
    if not _WIN:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = (
            ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int)
        user32.SendInput.restype = ctypes.c_uint
        user32.GetCursorPos.argtypes = (ctypes.POINTER(_POINT),)
        user32.GetCursorPos.restype = ctypes.c_int
        user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
        user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.VkKeyScanW.argtypes = (ctypes.c_wchar,)
        user32.VkKeyScanW.restype = ctypes.c_short
        _WIN["user32"] = user32
    return _WIN["user32"]


def ensure_dpi_awareness() -> None:
    """Make coordinates physical pixels so screenshots and clicks agree."""
    global _DPI_READY
    if _DPI_READY or not IS_WINDOWS:
        return
    try:
        user32 = _win()
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                shcore = ctypes.WinDLL("shcore")
                shcore.SetProcessDpiAwareness(2)
            except Exception:
                user32.SetProcessDPIAware()
    except Exception:
        pass
    _DPI_READY = True


def _check(result: int) -> None:
    if not result:
        raise OSError(f"SendInput failed (error {ctypes.get_last_error()})")


def _send(*inputs: _INPUT) -> None:
    array = (_INPUT * len(inputs))(*inputs)
    _check(_win().SendInput(len(inputs), array, ctypes.sizeof(_INPUT)))


def _mouse_input(flags: int, data: int = 0) -> _INPUT:
    return _INPUT(type=_INPUT_MOUSE,
                  u=_INPUTUNION(mi=_MOUSEINPUT(0, 0, data, flags, 0, 0)))


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    return _INPUT(type=_INPUT_KEYBOARD,
                  u=_INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))


# --------------------------------------------------------------------- screen
def position() -> tuple[int, int]:
    ensure_dpi_awareness()
    if not IS_WINDOWS:
        return _pyautogui().position()
    point = _POINT()
    _check(_win().GetCursorPos(ctypes.byref(point)))
    return int(point.x), int(point.y)


def screen_size() -> tuple[int, int]:
    ensure_dpi_awareness()
    if not IS_WINDOWS:
        size = _pyautogui().size()
        return int(size[0]), int(size[1])
    user32 = _win()
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def virtual_screen() -> tuple[int, int, int, int]:
    """Return (x, y, width, height) for the whole multi-monitor desktop."""
    ensure_dpi_awareness()
    if not IS_WINDOWS:
        width, height = screen_size()
        return 0, 0, width, height
    user32 = _win()
    return (
        int(user32.GetSystemMetrics(76)),
        int(user32.GetSystemMetrics(77)),
        int(user32.GetSystemMetrics(78)),
        int(user32.GetSystemMetrics(79)),
    )


# ---------------------------------------------------------------------- mouse
def move_mouse(x: int, y: int, duration: float = 0.0) -> tuple[int, int]:
    ensure_dpi_awareness()
    x, y = int(x), int(y)
    if not IS_WINDOWS:
        pyautogui = _pyautogui()
        pyautogui.moveTo(x, y, duration=max(0.0, float(duration)))
        return x, y
    if duration and duration > 0:
        start_x, start_y = position()
        steps = max(1, min(60, int(duration / 0.01)))
        for step in range(1, steps + 1):
            fraction = step / steps
            cx = int(start_x + (x - start_x) * fraction)
            cy = int(start_y + (y - start_y) * fraction)
            _win().SetCursorPos(cx, cy)
            time.sleep(duration / steps)
    else:
        _win().SetCursorPos(x, y)
    return x, y


def click(x: int | None = None, y: int | None = None, *, button: str = "left",
          clicks: int = 1, interval: float = 0.05) -> dict[str, object]:
    ensure_dpi_awareness()
    clicks = max(1, min(int(clicks), 3))
    button = button.lower()
    if button not in _BUTTONS:
        raise ValueError("button must be left, right or middle")
    if x is not None and y is not None:
        move_mouse(x, y)
    if not IS_WINDOWS:
        pyautogui = _pyautogui()
        pyautogui.click(button=button, clicks=clicks, interval=max(0.0, interval))
    else:
        down, up = _BUTTONS[button]
        for index in range(clicks):
            _send(_mouse_input(down), _mouse_input(up))
            if index < clicks - 1:
                time.sleep(max(0.0, interval))
    return {"button": button, "clicks": clicks, "position": position()}


def scroll(amount: float, x: int | None = None, y: int | None = None) -> int:
    """Scroll vertically; positive is up, negative is down (in wheel notches)."""
    ensure_dpi_awareness()
    notches = int(round(float(amount)))
    if notches == 0:
        notches = 1 if amount > 0 else -1
    if x is not None and y is not None:
        move_mouse(x, y)
    if not IS_WINDOWS:
        _pyautogui().scroll(notches)
    else:
        _send(_mouse_input(_MOUSEEVENTF_WHEEL, notches * _WHEEL_DELTA))
    return notches


def drag(x1: int, y1: int, x2: int, y2: int, *,
         button: str = "left", duration: float = 0.3) -> dict[str, object]:
    ensure_dpi_awareness()
    button = button.lower()
    if button not in _BUTTONS:
        raise ValueError("button must be left, right or middle")
    move_mouse(x1, y1)
    down, up = _BUTTONS[button]
    if not IS_WINDOWS:
        pyautogui = _pyautogui()
        pyautogui.mouseDown(button=button)
        try:
            pyautogui.moveTo(x2, y2, duration=max(0.0, duration))
        finally:
            pyautogui.mouseUp(button=button)
    else:
        _send(_mouse_input(down))
        try:
            time.sleep(0.05)
            move_mouse(x2, y2, duration=max(0.0, duration))
        finally:
            _send(_mouse_input(up))
    return {"from": [x1, y1], "to": [x2, y2], "button": button}


# ------------------------------------------------------------------- keyboard
def _vk(name: str) -> int:
    key = name.strip().lower()
    if key in _VK:
        return _VK[key]
    if len(key) == 1:
        if key.isalpha() or key.isdigit():
            return ord(key.upper())
        result = _win().VkKeyScanW(key)
        if result == -1:
            raise ValueError(f"unsupported key: {name!r}")
        return int(result) & 0xFF
    raise ValueError(f"unknown key name: {name!r}")


def press_keys(combos: Iterable[str]) -> list[str]:
    """Press one or more key combinations, e.g. ``["ctrl+s"]`` or ``["enter"]``."""
    ensure_dpi_awareness()
    pressed: list[str] = []
    seq = [str(item) for item in combos]
    if not IS_WINDOWS:
        pyautogui = _pyautogui()
        for combo in seq:
            parts = [part.strip() for part in combo.split("+") if part.strip()]
            if len(parts) > 1:
                pyautogui.hotkey(*parts)
            else:
                pyautogui.press(parts[0] if parts else combo)
            pressed.append(combo)
        return pressed

    for combo in seq:
        parts = [part.strip() for part in combo.split("+") if part.strip()]
        if not parts:
            continue
        vks = [_vk(part) for part in parts]
        for vk in vks:
            _send(_key_input(vk=vk))
        for vk in reversed(vks):
            _send(_key_input(vk=vk, flags=_KEYEVENTF_KEYUP))
        pressed.append(combo)
    return pressed


def type_text(text: str, interval: float = 0.0) -> int:
    """Type arbitrary Unicode text using keyboard input events."""
    ensure_dpi_awareness()
    if not text:
        return 0
    if not IS_WINDOWS:
        _pyautogui().write(text, interval=max(0.0, float(interval)))
        return len(text)

    data = text.encode("utf-16-le")
    typed = 0
    for offset in range(0, len(data), 2):
        unit = int.from_bytes(data[offset:offset + 2], "little")
        if unit == 0x0A:
            _send(_key_input(vk=0x0D), _key_input(vk=0x0D, flags=_KEYEVENTF_KEYUP))
        elif unit == 0x09:
            _send(_key_input(vk=0x09), _key_input(vk=0x09, flags=_KEYEVENTF_KEYUP))
        else:
            _send(
                _key_input(scan=unit, flags=_KEYEVENTF_UNICODE),
                _key_input(scan=unit, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP),
            )
        typed += 1
        if interval > 0:
            time.sleep(interval)
    return typed


# -------------------------------------------------------------------- fallback
def _pyautogui():
    if os.name == "nt":  # pragma: no cover - defensive
        raise NotConfiguredError("this platform should use the native backend")
    try:
        import pyautogui  # type: ignore
    except Exception as exc:  # pragma: no cover - platform dependent
        raise NotConfiguredError(
            "desktop control needs pyautogui on this platform") from exc
    pyautogui.FAILSAFE = True
    return pyautogui
