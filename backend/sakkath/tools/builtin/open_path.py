"""``open_path`` — reveal a file/folder or open an http(s) URL.

Executable/script extensions are refused: launching code goes through the
allow-listed, confirmed ``run_command`` tool instead.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sakkath.errors import ToolExecutionError
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec

_BLOCKED_SUFFIXES = {
    ".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".ps1", ".psm1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".cpl", ".reg",
    ".lnk", ".jar", ".py", ".pyw", ".ahk", ".appx", ".msix",
}


def _launch(target: str) -> None:
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
        return
    command = ["open", target] if sys.platform == "darwin" else ["xdg-open", target]
    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        raise ToolExecutionError("the system could not open the path")


async def _open_path(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    value = str(args.get("target", "")).strip()
    if not value:
        raise ToolExecutionError("target is empty")

    parsed = urlparse(value)
    if parsed.scheme:
        if parsed.scheme.lower() not in {"http", "https"}:
            raise ToolExecutionError("only http(s) URLs may be opened")
        opened = await asyncio.to_thread(webbrowser.open, value, new=2)
        if not opened:
            raise ToolExecutionError("the system browser refused to open the URL")
        return ToolResult.success({"target": value, "kind": "url", "opened": True})

    path = Path(value).expanduser()
    if not path.exists():
        raise ToolExecutionError(f"path does not exist: {value}")
    if path.suffix.lower() in _BLOCKED_SUFFIXES:
        raise ToolExecutionError(
            "refusing to open executable/script files; use run_command with an "
            "allow-listed program instead")
    try:
        await asyncio.to_thread(_launch, str(path.resolve()))
    except ToolExecutionError:
        raise
    except Exception as exc:  # noqa: BLE001 - OS shell integration
        raise ToolExecutionError(f"could not open path: {exc}") from exc
    return ToolResult.success({
        "target": str(path),
        "kind": "dir" if path.is_dir() else "file",
        "opened": True,
    })


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="open_path",
        description=(
            "Open a file, folder or http(s) URL with the default application. "
            "Executable/script files are refused."
        ),
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "minLength": 1, "maxLength": 2048},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
        handler=_open_path,
        permission=PermissionLevel.SYSTEM,
        risk=30,
        requires_confirmation=False,
        timeout_s=15.0,
        tags=["computer", "files"],
    ))
