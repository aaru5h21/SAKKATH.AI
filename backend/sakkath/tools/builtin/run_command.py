"""``run_command`` — run an allow-listed program without a shell.

Safety property: arguments are passed as an argv array to
``create_subprocess_exec`` (never ``shell=True``), the executable must appear on
``tools.command_allowlist``, and the call always asks the user first.
"""

from __future__ import annotations

from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.system.paths import resolve_within, workspace_root
from sakkath.system.shell import is_allowed, run_process, validate_argv
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec


async def _run_command(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    program, argv = validate_argv(args.get("program"), args.get("args"))

    tools = getattr(getattr(ctx, "settings", None), "tools", None)
    allowlist = list(getattr(tools, "command_allowlist", []) or [])
    if not is_allowed(program, allowlist):
        raise ToolExecutionError(
            f"program {program!r} is not on tools.command_allowlist "
            f"({', '.join(sorted(allowlist)) or 'empty'})")

    root = workspace_root(ctx)
    cwd_value = str(args.get("cwd", "") or ".").strip() or "."
    workdir = resolve_within(root, cwd_value)

    try:
        timeout_s = float(args.get("timeout_s", 30))
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError("timeout_s must be a number") from exc
    timeout_s = max(1.0, min(timeout_s, 120.0))

    result = await run_process(
        program, argv, cwd=str(workdir), timeout_s=timeout_s)
    return ToolResult.success(result)


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="run_command",
        description=(
            "Run an allow-listed command-line program inside the workspace and "
            "return its output. No shell is used; pass the program and an "
            "argument array separately. Always requires user confirmation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "program": {"type": "string", "minLength": 1, "maxLength": 260,
                            "description": "Executable name, e.g. 'git' or 'python'."},
                "args": {"type": "array", "maxItems": 32,
                         "items": {"type": "string", "maxLength": 4000},
                         "description": "Arguments, one array entry per argument."},
                "cwd": {"type": "string", "maxLength": 500,
                        "description": "Working directory inside the workspace."},
                "timeout_s": {"type": "number", "minimum": 1, "maximum": 120},
            },
            "required": ["program"],
            "additionalProperties": False,
        },
        handler=_run_command,
        permission=PermissionLevel.DANGEROUS,
        risk=90,
        requires_confirmation=True,
        timeout_s=130.0,
        tags=["computer", "shell", "destructive"],
    ))
