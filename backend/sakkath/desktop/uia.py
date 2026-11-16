"""Windows UI Automation reader with no third-party Python dependency."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from sakkath.logging_setup import get_logger

log = get_logger("desktop.uia")

_SCRIPT = Path(__file__).with_name("uia.ps1")


class UIAReader:
    def __init__(self) -> None:
        self.available = False
        self.unavailable_reason: str | None = None
        self._powershell: str | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            self.unavailable_reason = "UI Automation is Windows-only"
            return
        self._powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if not self._powershell:
            self.unavailable_reason = "PowerShell not found"
            return
        if not _SCRIPT.is_file():
            self.unavailable_reason = "uia.ps1 missing"
            return
        self.available = True

    def find(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        query = str(query or "").strip()[:200]
        if not query:
            return []
        return self._run("find", query, max(1, min(int(limit), 30)))

    def tree(self, limit: int = 40) -> list[dict[str, Any]]:
        return self._run("tree", "", max(1, min(int(limit), 80)))

    def _run(self, mode: str, query: str, limit: int) -> list[dict[str, Any]]:
        if not self.available or self._powershell is None:
            return []
        command = [
            self._powershell, "-NoProfile", "-NonInteractive", "-STA",
            "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT),
            mode, query, str(limit),
        ]
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=12.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            log.debug("uia query timed out", extra={"mode": mode})
            return []
        except OSError as exc:
            log.debug("uia query failed", extra={"error": str(exc)})
            return []
        raw = (completed.stdout or "").strip()
        if not raw:
            return []
        start = min(
            (index for index in (raw.find("["), raw.find("{")) if index >= 0),
            default=-1,
        )
        if start < 0:
            return []
        try:
            payload = json.loads(raw[start:])
        except json.JSONDecodeError:
            log.debug("uia returned malformed json", extra={"raw": raw[:200]})
            return []
        if isinstance(payload, dict):
            payload = [payload]
        if not isinstance(payload, list):
            return []
        elements: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            try:
                width = int(item.get("width", 0))
                height = int(item.get("height", 0))
                if width <= 0 or height <= 0:
                    continue
                elements.append({
                    "name": name[:240],
                    "control_type": str(item.get("control_type", ""))[:60],
                    "automation_id": str(item.get("automation_id", ""))[:120],
                    "class_name": str(item.get("class_name", ""))[:120],
                    "x": int(item.get("x", 0)),
                    "y": int(item.get("y", 0)),
                    "width": width,
                    "height": height,
                    "center": [int(item.get("x", 0)) + width // 2,
                               int(item.get("y", 0)) + height // 2],
                    "enabled": bool(item.get("enabled", True)),
                    "offscreen": bool(item.get("offscreen", False)),
                    "depth": int(item.get("depth", 0)),
                })
            except (TypeError, ValueError):
                continue
        return elements
