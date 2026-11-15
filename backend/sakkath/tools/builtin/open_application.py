"""``open_application`` — launch an allow-listed application.

Security: the application must be present in ``tools.applications`` in the
config; argv is a fixed list from that config — nothing from the model is ever
concatenated into a shell string, and no shell is involved at all.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.tools.builtin._util import resolve_executable
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec

# Keep child-process waiters alive until they finish (a bare task created in a
# handler would be garbage-collected, leaking zombie processes).
_REAPERS: set[asyncio.Task[None]] = set()


async def _reap(process: asyncio.subprocess.Process) -> None:
    try:
        await process.wait()
    except Exception:  # noqa: BLE001 - the app may exit however it likes
        pass


def _track(process: asyncio.subprocess.Process) -> None:
    task = asyncio.create_task(_reap(process))
    _REAPERS.add(task)
    task.add_done_callback(_REAPERS.discard)


async def _open_application(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    name = str(args["name"]).strip().lower()
    applications: dict[str, list[str]] = ctx.settings.tools.applications

    if name not in applications:
        raise ToolExecutionError(
            f"'{name}' is not an allowed application. "
            f"Configured applications: {', '.join(sorted(applications))}"
        )

    argv = list(applications[name])
    executable = resolve_executable(argv[0])
    if executable is None:
        raise ToolExecutionError(
            f"could not find executable '{argv[0]}' for '{name}' on this system "
            "(check tools.applications in config/sakkath.yaml)"
        )

    try:
        process = await asyncio.create_subprocess_exec(
            executable, *argv[1:],
            env=dict(os.environ),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=str(ctx.settings.security.workspace_root),
        )
    except OSError as exc:
        raise ToolExecutionError(f"failed to launch '{name}': {exc}") from exc

    _track(process)

    return ToolResult.success({
        "application": name,
        "executable": executable,
        "pid": process.pid,
    })


SPEC = ToolSpec(
    name="open_application",
    description=(
        "Launch a desktop application on this computer. The application must be "
        "in the configured allow-list; see the tool error message for available names."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Application identifier, e.g. 'chrome', 'notepad', 'calculator'.",
                "minLength": 1,
                "maxLength": 64,
            }
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    handler=_open_application,
    permission=PermissionLevel.SYSTEM,
    risk=30,
    requires_confirmation=False,   # the user asked for it explicitly
    timeout_s=20.0,
    tags=["desktop", "launch"],
)


def register(registry: ToolRegistry) -> None:
    registry.register(SPEC)
