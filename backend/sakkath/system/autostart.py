"""Launch-at-login registration for Windows, macOS and Linux."""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
APP_NAME = "Sakkath"
_WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_MAC_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.sakkath.agent.plist"
_LINUX_DESKTOP = Path.home() / ".config" / "autostart" / "sakkath.desktop"


def _python_executable() -> str:
    if sys.platform == "win32":
        candidate = Path(sys.executable).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _launcher() -> Path:
    path = BACKEND_ROOT / "data" / "sakkath_autostart.cmd"
    path.parent.mkdir(parents=True, exist_ok=True)
    python = _python_executable()
    path.write_text(
        "@echo off\r\n"
        f'cd /d "{BACKEND_ROOT}"\r\n'
        f'"{python}" -m sakkath\r\n',
        encoding="utf-8",
    )
    return path


def is_enabled() -> bool:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, APP_NAME)
                return bool(str(value).strip())
        except (FileNotFoundError, OSError):
            return False
    if sys.platform == "darwin":
        return _MAC_PLIST.is_file()
    return _LINUX_DESKTOP.is_file()


def set_enabled(enabled: bool) -> dict[str, object]:
    try:
        if enabled:
            _enable()
        else:
            _disable()
    except OSError as exc:
        return {"ok": False, "enabled": is_enabled(), "error": str(exc)}
    return {"ok": True, "enabled": is_enabled()}


def _enable() -> None:
    if sys.platform == "win32":
        import winreg
        launcher = _launcher()
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{launcher}"')
        return
    if sys.platform == "darwin":
        _MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "Label": "com.sakkath.agent",
            "ProgramArguments": [_python_executable(), "-m", "sakkath"],
            "WorkingDirectory": str(BACKEND_ROOT),
            "RunAtLoad": True,
            "KeepAlive": False,
            "StandardOutPath": str(BACKEND_ROOT / "logs" / "autostart.log"),
            "StandardErrorPath": str(BACKEND_ROOT / "logs" / "autostart.err.log"),
        }
        with _MAC_PLIST.open("wb") as handle:
            plistlib.dump(payload, handle)
        return
    _LINUX_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    _LINUX_DESKTOP.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Comment=Start the Sakkath assistant\n"
        f'Exec="{_python_executable()}" -m sakkath\n'
        f"Path={BACKEND_ROOT}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )


def _disable() -> None:
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY,
                                0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass
        launcher = BACKEND_ROOT / "data" / "sakkath_autostart.cmd"
        try:
            launcher.unlink()
        except FileNotFoundError:
            pass
        return
    target = _MAC_PLIST if sys.platform == "darwin" else _LINUX_DESKTOP
    try:
        target.unlink()
    except FileNotFoundError:
        pass


def command_preview() -> str:
    return f'"{_python_executable()}" -m sakkath'
