"""Windows capture exclusion and top-level window helpers."""

from __future__ import annotations

import ctypes
import sys
import threading

IS_WINDOWS = sys.platform == "win32"
WDA_EXCLUDEFROMCAPTURE = 0x00000011
WDA_NONE = 0x00000000

_user32 = ctypes.WinDLL("user32", use_last_error=True) if IS_WINDOWS else None


def exclude_hwnd(hwnd: int, enabled: bool = True) -> bool:
    """Exclude one HWND from screenshots/screen shares (Windows 10 2004+)."""
    if not IS_WINDOWS or not hwnd or _user32 is None:
        return False
    affinity = WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE
    try:
        return bool(_user32.SetWindowDisplayAffinity(int(hwnd), affinity))
    except Exception:
        return False


def _enum_windows() -> list[tuple[int, str]]:
    if not IS_WINDOWS or _user32 is None:
        return []
    found: list[tuple[int, str]] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd: int, _lparam: int) -> bool:
        length = _user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buffer, length + 1)
        found.append((int(hwnd), buffer.value))
        return True

    _user32.EnumWindows(callback_type(_callback), 0)
    return found


def find_windows(prefixes: tuple[str, ...] = ("SAKKATH",)) -> list[tuple[int, str]]:
    if not IS_WINDOWS:
        return []
    prefixes = tuple(item.casefold() for item in prefixes)
    return [
        (hwnd, title) for hwnd, title in _enum_windows()
        if any(title.casefold().startswith(prefix) for prefix in prefixes)
    ]


def apply_exclusion(prefixes: tuple[str, ...] = ("SAKKATH",),
                    enabled: bool = True) -> int:
    return sum(1 for hwnd, _title in find_windows(prefixes) if exclude_hwnd(hwnd, enabled))


def hide_windows(prefixes: tuple[str, ...] = ("SAKKATH",),
                 hide: bool = True) -> int:
    if not IS_WINDOWS or _user32 is None:
        return 0
    count = 0
    for hwnd, _title in find_windows(prefixes):
        try:
            _user32.ShowWindow(hwnd, 0 if hide else 9)
            count += 1
        except Exception:
            continue
    return count


class CaptureGuard:
    def __init__(self, prefixes: tuple[str, ...] = ("SAKKATH",),
                 interval_s: float = 2.5) -> None:
        self.prefixes = prefixes
        self.interval_s = interval_s
        self.enabled = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled) and IS_WINDOWS
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="capture-guard",
                                        daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            if self.enabled:
                apply_exclusion(self.prefixes, True)

    def set_enabled(self, enabled: bool) -> bool:
        self.enabled = bool(enabled) and IS_WINDOWS
        if self.enabled:
            apply_exclusion(self.prefixes, True)
        return self.enabled

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._stop.clear()
        self.enabled = False
