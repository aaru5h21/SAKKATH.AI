"""Built-in tool pack.

Adding a new tool
------------------
1. create ``tools/builtin/my_tool.py`` with a ``SPEC = ToolSpec(...)``
   and a handler ``(args, ctx) -> ToolResult``,
2. add ``from . import my_tool`` and call ``my_tool.register(registry)``
   in :func:`register_builtin_tools`,
3. nothing else changes — the registry exports it to the LLM automatically
   and the executor applies validation/permissions/confirmation.

Tool families added for computer control/vision can be disabled from config
(``tools.computer_control``, ``tools.file_ops``, ``tools.shell_commands``,
``tools.screen_vision``).
"""

from __future__ import annotations

from typing import Any

from sakkath.logging_setup import get_logger
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.builtin import (
    desktop_control,
    files,
    media,
    open_application,
    open_path,
    open_website,
    run_command,
    screen_vision,
    screenshot,
    search_web,
    system_info,
)

log = get_logger("tools.builtin")

_MODULES = (
    open_application,
    open_website,
    search_web,
    screenshot,
    system_info,
    media,
)

_OPTIONAL_FAMILIES = (
    ("computer_control", (desktop_control, open_path)),
    ("file_ops", (files,)),
    ("shell_commands", (run_command,)),
    ("screen_vision", (screen_vision,)),
)


def _enabled(settings: Any, flag: str) -> bool:
    if settings is None:
        return True
    tools = getattr(settings, "tools", None)
    return bool(getattr(tools, flag, True))


def register_builtin_tools(registry: ToolRegistry, settings: Any = None) -> list[str]:
    for module in _MODULES:
        module.register(registry)
    for flag, modules in _OPTIONAL_FAMILIES:
        if not _enabled(settings, flag):
            log.info("built-in tool family disabled", extra={"family": flag})
            continue
        for module in modules:
            module.register(registry)
    names = registry.names()
    log.info("built-in tools registered", extra={"count": len(names), "tools": ",".join(names)})
    return names
