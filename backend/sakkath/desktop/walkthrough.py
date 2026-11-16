"""UI Automation, on-screen annotation and guided click-through tools."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from sakkath.desktop.input import wait_for_click
from sakkath.desktop.overlay import DesktopOverlay
from sakkath.desktop.uia import UIAReader
from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.logging_setup import get_logger
from sakkath.tools.builtin import screen_vision
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec

log = get_logger("desktop.walkthrough")


def _best(element: dict[str, Any], target: str) -> tuple[Any, ...]:
    area = int(element.get("width", 0)) * int(element.get("height", 0))
    return (
        str(element.get("name", "")).casefold() != target.casefold(),
        bool(element.get("offscreen")),
        not bool(element.get("enabled", True)),
        area,
    )


def _rect(element: dict[str, Any]) -> dict[str, int]:
    return {
        "x": int(element["x"]), "y": int(element["y"]),
        "width": int(element["width"]), "height": int(element["height"]),
    }


async def _uia_target(uia: UIAReader, target: str) -> dict[str, Any] | None:
    matches = await asyncio.to_thread(uia.find, target, 8)
    matches = [item for item in matches if not item.get("offscreen")]
    if not matches:
        return None
    return min(matches, key=lambda item: _best(item, target))


async def _ocr_target(target: str, ctx: ToolContext) -> dict[str, Any] | None:
    result = await screen_vision._find_text(
        {"query": target, "monitor": "all", "max_results": 8}, ctx)
    if not result.ok or not result.data:
        return None
    matches = result.data.get("matches") or []
    if not matches:
        return None
    item = matches[0]
    return {
        "name": str(item.get("text", target)),
        "x": int(item["screen_x"]), "y": int(item["screen_y"]),
        "width": int(item["screen_width"]), "height": int(item["screen_height"]),
    }


async def _inspect_ui_tree(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    uia = _uia(ctx)
    if not uia.available:
        return ToolResult.failure(uia.unavailable_reason or "UI Automation unavailable")
    try:
        limit = int(args.get("max_results", 40))
    except (TypeError, ValueError):
        limit = 40
    elements = await asyncio.to_thread(uia.tree, limit)
    return ToolResult.success({
        "available": True,
        "count": len(elements),
        "elements": elements,
    })


async def _find_ui_element(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    uia = _uia(ctx)
    query = str(args.get("query", "")).strip()
    if not query:
        return ToolResult.failure("query is empty")
    try:
        limit = int(args.get("max_results", 5))
    except (TypeError, ValueError):
        limit = 5
    matches = await asyncio.to_thread(uia.find, query, limit)
    matches = [item for item in matches if not item.get("offscreen")]
    if matches:
        return ToolResult.success({
            "source": "uia", "query": query, "found": len(matches),
            "matches": matches,
        })
    if args.get("allow_ocr", True):
        ocr = await screen_vision._find_text(
            {"query": query, "monitor": "all", "max_results": limit}, ctx)
        if ocr.ok and ocr.data and ocr.data.get("matches"):
            return ToolResult.success({
                "source": "ocr", "query": query,
                "found": ocr.data.get("found", 0),
                "matches": [
                    {
                        "name": item.get("text", query),
                        "x": item.get("screen_x", 0), "y": item.get("screen_y", 0),
                        "width": item.get("screen_width", 0),
                        "height": item.get("screen_height", 0),
                        "control_type": "Text",
                    }
                    for item in ocr.data["matches"]
                ],
            })
    return ToolResult.success({
        "source": "none", "query": query, "found": 0, "matches": [],
        "uia_reason": uia.unavailable_reason,
    })


async def _guide_click(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    overlay = _overlay(ctx)
    if overlay is None or not overlay.available:
        return ToolResult.failure(
            overlay.unavailable_reason if overlay else "desktop overlay unavailable")
    raw_steps = args.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        return ToolResult.failure("steps must be a non-empty array")
    steps: list[dict[str, Any]] = []
    for item in raw_steps[:10]:
        if not isinstance(item, dict):
            continue
        target = str(item.get("target", "")).strip()
        if not target:
            continue
        try:
            timeout_s = float(item.get("timeout_s", 40.0))
        except (TypeError, ValueError):
            timeout_s = 40.0
        steps.append({
            "target": target[:200],
            "instruction": str(item.get("instruction", ""))[:240],
            "timeout_s": max(5.0, min(timeout_s, 120.0)),
        })
    if not steps:
        return ToolResult.failure("no valid steps with a target")

    uia = _uia(ctx)
    prefer_uia = bool(args.get("prefer_uia", True))
    allow_ocr = bool(args.get("allow_ocr", True))
    bus = _bus(ctx)
    completed: list[dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        target = step["target"]
        match = None
        source = "uia"
        if prefer_uia and uia.available:
            match = await _uia_target(uia, target)
        if match is None and allow_ocr:
            match = await _ocr_target(target, ctx)
            source = "ocr"
        if match is None:
            if bus is not None:
                await bus.publish(Topics.UI_TOAST, {
                    "text": f"Step {index}/{len(steps)}: could not find '{target}'",
                    "kind": "error",
                }, source="walkthrough")
            return ToolResult.failure(
                f"step {index} target {target!r} was not found; "
                f"{len(completed)} step(s) completed")
        rect = _rect(match)
        label = step["instruction"] or target
        await asyncio.to_thread(
            overlay.highlight, rect, f"{index}/{len(steps)}  {label}", 120.0)
        if bus is not None:
            await bus.publish(Topics.UI_TOAST, {
                "text": f"Step {index}/{len(steps)}: click {label}",
                "kind": "guide",
            }, source="walkthrough")
        clicked = await asyncio.to_thread(
            wait_for_click, rect, step["timeout_s"])
        await asyncio.to_thread(overlay.clear)
        if clicked is None:
            return ToolResult.failure(
                f"step {index} timed out waiting for a click on {label!r}; "
                f"{len(completed)} step(s) completed")
        completed.append({
            "step": index, "target": target, "source": source,
            "rect": rect, "clicked": [clicked["x"], clicked["y"]],
        })
        await asyncio.sleep(0.35)
    return ToolResult.success({
        "completed": len(completed), "steps": completed,
    })


async def _annotate_screen(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    overlay = _overlay(ctx)
    if overlay is None or not overlay.available:
        return ToolResult.failure(
            overlay.unavailable_reason if overlay else "desktop overlay unavailable")
    shapes = args.get("shapes")
    if not isinstance(shapes, list) or not shapes:
        return ToolResult.failure("shapes must be a non-empty array")
    try:
        ttl_s = float(args.get("ttl_s", 8.0))
    except (TypeError, ValueError):
        ttl_s = 8.0
    ok = await asyncio.to_thread(overlay.annotate, shapes, max(1.0, min(ttl_s, 120.0)))
    if not ok:
        return ToolResult.failure("could not draw annotations")
    return ToolResult.success({"drawn": len(shapes), "ttl_s": ttl_s})


def _overlay(ctx: ToolContext) -> DesktopOverlay | None:
    return getattr(ctx, "overlay", None)


def _uia(ctx: ToolContext) -> UIAReader:
    return getattr(ctx, "uia", UIAReader())


def _bus(ctx: ToolContext) -> EventBus | None:
    return getattr(ctx, "bus", None)


_SHAPE_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string",
                 "enum": ["rect", "circle", "line", "arrow", "label", "bubble"]},
        "x": {"type": "number"}, "y": {"type": "number"},
        "width": {"type": "number"}, "height": {"type": "number"},
        "x2": {"type": "number"}, "y2": {"type": "number"},
        "text": {"type": "string", "maxLength": 240},
        "color": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
        "stroke": {"type": "number", "minimum": 1, "maximum": 12},
    },
    "required": ["type", "x", "y"],
    "additionalProperties": False,
}

_STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "minLength": 1, "maxLength": 200},
        "instruction": {"type": "string", "maxLength": 240},
        "timeout_s": {"type": "number", "minimum": 5, "maximum": 120},
    },
    "required": ["target"],
    "additionalProperties": False,
}


def register_walkthrough_tools(registry: ToolRegistry, overlay: DesktopOverlay,
                               uia: UIAReader) -> None:
    registry.register(ToolSpec(
        name="inspect_ui_tree",
        description=("Read the foreground Windows UI Automation tree (element names, "
                     "types and screen bounds). Use before target discovery when "
                     "find_ui_element is not enough."),
        parameters={
            "type": "object",
            "properties": {
                "max_results": {"type": "integer", "minimum": 1, "maximum": 80},
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=_inspect_ui_tree,
        permission=PermissionLevel.SYSTEM,
        risk=45,
        requires_confirmation=True,
        timeout_s=20.0,
        tags=["uia", "desktop", "privacy"],
    ))
    registry.register(ToolSpec(
        name="find_ui_element",
        description=("Find a visible control by accessible name using Windows UI "
                     "Automation, falling back to screen OCR. Returns screen bounds."),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 30},
                "allow_ocr": {"type": "boolean"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=_find_ui_element,
        permission=PermissionLevel.SYSTEM,
        risk=45,
        requires_confirmation=True,
        timeout_s=25.0,
        tags=["uia", "vision", "privacy"],
    ))
    registry.register(ToolSpec(
        name="guide_click",
        description=("Guide the user through on-screen steps. Highlights each target, "
                     "waits for the user to click it, then advances. Never clicks for "
                     "the user."),
        parameters={
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": _STEP_SCHEMA,
                          "minItems": 1, "maxItems": 10},
                "prefer_uia": {"type": "boolean"},
                "allow_ocr": {"type": "boolean"},
            },
            "required": ["steps"],
            "additionalProperties": False,
        },
        handler=_guide_click,
        permission=PermissionLevel.SYSTEM,
        risk=65,
        requires_confirmation=True,
        timeout_s=600.0,
        tags=["uia", "guide", "desktop", "privacy"],
    ))
    registry.register(ToolSpec(
        name="annotate_screen",
        description=("Draw transient highlights, arrows, labels or bubbles over the "
                     "desktop to explain something visually."),
        parameters={
            "type": "object",
            "properties": {
                "shapes": {"type": "array", "items": _SHAPE_SCHEMA,
                           "minItems": 1, "maxItems": 32},
                "ttl_s": {"type": "number", "minimum": 1, "maximum": 120},
            },
            "required": ["shapes"],
            "additionalProperties": False,
        },
        handler=_annotate_screen,
        permission=PermissionLevel.SYSTEM,
        risk=15,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["overlay", "annotation", "desktop"],
    ))
