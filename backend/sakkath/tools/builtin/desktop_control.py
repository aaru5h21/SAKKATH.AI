"""Mouse and keyboard tools (low-risk actions run without a prompt)."""

from __future__ import annotations

import asyncio
from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.system import desktop
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec

_MAX_TEXT = 4000


def _int_arg(args: dict[str, Any], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError(f"{key} must be an integer") from exc


def _clamp(x: int, y: int) -> tuple[int, int]:
    left, top, width, height = desktop.virtual_screen()
    x = max(left, min(x, left + max(0, width - 1)))
    y = max(top, min(y, top + max(0, height - 1)))
    return x, y


def _pair(args: dict[str, Any]) -> tuple[int | None, int | None]:
    x = _int_arg(args, "x")
    y = _int_arg(args, "y")
    if (x is None) != (y is None):
        raise ToolExecutionError("x and y must be provided together")
    if x is not None and y is not None:
        return _clamp(x, y)
    return None, None


async def _guard(call, *args, **kwargs):
    try:
        return await asyncio.to_thread(call, *args, **kwargs)
    except ToolExecutionError:
        raise
    except Exception as exc:  # noqa: BLE001 - OS/input failures
        raise ToolExecutionError(f"desktop action failed: {exc}") from exc


async def _move_mouse(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    x = _int_arg(args, "x")
    y = _int_arg(args, "y")
    if x is None or y is None:
        raise ToolExecutionError("x and y are required")
    x, y = _clamp(x, y)
    try:
        duration = max(0.0, min(float(args.get("duration", 0.15)), 2.0))
    except (TypeError, ValueError):
        duration = 0.15
    await _guard(desktop.move_mouse, x, y, duration)
    return ToolResult.success({"action": "move_mouse", "x": x, "y": y})


async def _click(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    x, y = _pair(args)
    button = str(args.get("button", "left")).lower()
    try:
        clicks = int(args.get("clicks", 1))
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError("clicks must be an integer") from exc
    result = await _guard(desktop.click, x, y, button=button, clicks=clicks)
    return ToolResult.success({"action": "click", **result})


async def _scroll(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        amount = int(args.get("amount", -3))
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError("amount must be an integer") from exc
    amount = max(-50, min(amount, 50))
    x, y = _pair(args)
    notches = await _guard(desktop.scroll, amount, x, y)
    return ToolResult.success({"action": "scroll", "amount": notches})


async def _type_text(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    text = str(args.get("text", ""))
    if not text:
        raise ToolExecutionError("text is empty")
    if len(text) > _MAX_TEXT:
        raise ToolExecutionError(f"text too long (max {_MAX_TEXT} chars)")
    try:
        interval = max(0.0, min(float(args.get("interval", 0.0)), 0.2))
    except (TypeError, ValueError):
        interval = 0.0
    typed = await _guard(desktop.type_text, text, interval)
    if args.get("press_enter"):
        await _guard(desktop.press_keys, ["enter"])
    return ToolResult.success({
        "action": "type_text", "characters": typed,
        "pressed_enter": bool(args.get("press_enter")),
    })


async def _press_keys(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = args.get("keys")
    if isinstance(raw, str):
        keys = [raw]
    elif isinstance(raw, list):
        keys = [str(item) for item in raw]
    else:
        raise ToolExecutionError("keys must be an array of key combos")
    keys = [item.strip() for item in keys if item.strip()][:10]
    if not keys:
        raise ToolExecutionError("keys is empty")
    pressed = await _guard(desktop.press_keys, keys)
    return ToolResult.success({"action": "press_keys", "pressed": pressed})


async def _drag(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    coords = []
    for key in ("x1", "y1", "x2", "y2"):
        value = _int_arg(args, key)
        if value is None:
            raise ToolExecutionError(f"{key} is required")
        coords.append(value)
    x1, y1 = _clamp(coords[0], coords[1])
    x2, y2 = _clamp(coords[2], coords[3])
    button = str(args.get("button", "left")).lower()
    try:
        duration = max(0.05, min(float(args.get("duration", 0.3)), 3.0))
    except (TypeError, ValueError):
        duration = 0.3
    result = await _guard(
        desktop.drag, x1, y1, x2, y2, button=button, duration=duration)
    return ToolResult.success({"action": "drag", **result})


_COORD_PROPS = {
    "x": {"type": "integer", "minimum": -32000, "maximum": 32000,
          "description": "Screen X in pixels (omit to use the current position)."},
    "y": {"type": "integer", "minimum": -32000, "maximum": 32000,
          "description": "Screen Y in pixels (omit to use the current position)."},
}


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="move_mouse",
        description="Move the mouse pointer to absolute screen coordinates.",
        parameters={
            "type": "object",
            "properties": {
                "x": _COORD_PROPS["x"], "y": _COORD_PROPS["y"],
                "duration": {"type": "number", "minimum": 0, "maximum": 2,
                             "description": "Seconds to animate the movement."},
            },
            "required": ["x", "y"],
            "additionalProperties": False,
        },
        handler=_move_mouse,
        permission=PermissionLevel.SYSTEM,
        risk=20,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["computer", "mouse"],
    ))

    registry.register(ToolSpec(
        name="click",
        description="Click the mouse at screen coordinates (or the current position).",
        parameters={
            "type": "object",
            "properties": {
                **_COORD_PROPS,
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=_click,
        permission=PermissionLevel.SYSTEM,
        risk=35,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["computer", "mouse"],
    ))

    registry.register(ToolSpec(
        name="scroll",
        description="Scroll the mouse wheel; positive is up, negative is down.",
        parameters={
            "type": "object",
            "properties": {
                "amount": {"type": "integer", "minimum": -50, "maximum": 50},
                **_COORD_PROPS,
            },
            "required": ["amount"],
            "additionalProperties": False,
        },
        handler=_scroll,
        permission=PermissionLevel.SYSTEM,
        risk=25,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["computer", "mouse"],
    ))

    registry.register(ToolSpec(
        name="type_text",
        description=(
            "Type text into the focused window using real keyboard events. "
            "Does not execute it as a command by itself."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": _MAX_TEXT},
                "interval": {"type": "number", "minimum": 0, "maximum": 0.2,
                             "description": "Delay between characters in seconds."},
                "press_enter": {"type": "boolean",
                                "description": "Press Enter after typing."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        handler=_type_text,
        permission=PermissionLevel.SYSTEM,
        risk=35,
        requires_confirmation=False,
        timeout_s=20.0,
        tags=["computer", "keyboard"],
    ))

    registry.register(ToolSpec(
        name="press_keys",
        description=(
            "Press keyboard shortcuts or keys, e.g. ['ctrl+s'], ['alt+tab'], "
            "['enter']. Each array entry is one combo pressed together."
        ),
        parameters={
            "type": "object",
            "properties": {
                "keys": {"type": "array", "minItems": 1, "maxItems": 10,
                         "items": {"type": "string", "minLength": 1, "maxLength": 40}},
            },
            "required": ["keys"],
            "additionalProperties": False,
        },
        handler=_press_keys,
        permission=PermissionLevel.SYSTEM,
        risk=30,
        requires_confirmation=False,
        timeout_s=15.0,
        tags=["computer", "keyboard"],
    ))

    registry.register(ToolSpec(
        name="drag",
        description="Drag the mouse from one screen point to another (e.g. to select or move windows).",
        parameters={
            "type": "object",
            "properties": {
                "x1": _COORD_PROPS["x"], "y1": _COORD_PROPS["y"],
                "x2": _COORD_PROPS["x"], "y2": _COORD_PROPS["y"],
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "duration": {"type": "number", "minimum": 0.05, "maximum": 3},
            },
            "required": ["x1", "y1", "x2", "y2"],
            "additionalProperties": False,
        },
        handler=_drag,
        permission=PermissionLevel.SYSTEM,
        risk=40,
        requires_confirmation=False,
        timeout_s=15.0,
        tags=["computer", "mouse"],
    ))
