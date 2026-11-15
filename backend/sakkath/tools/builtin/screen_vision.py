"""Screen reading tools: OCR text, locate it, and click it.

Every tool here reads the screen, which may contain anything, so each run is
confirmed by the user first. Coordinates handed back to the model are physical
screen pixels and can be fed straight into ``click``/``move_mouse``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.system import desktop
from sakkath.tools.builtin._util import ensure_workspace_subdir
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec
from sakkath.vision.ocr import OcrResult, recognize

_REGION_SCHEMA = {
    "type": "object",
    "properties": {
        "x": {"type": "integer", "minimum": -32000, "maximum": 32000},
        "y": {"type": "integer", "minimum": -32000, "maximum": 32000},
        "width": {"type": "integer", "minimum": 1, "maximum": 32000},
        "height": {"type": "integer", "minimum": 1, "maximum": 32000},
    },
    "required": ["x", "y", "width", "height"],
    "additionalProperties": False,
    "description": "Optional screen rectangle to limit OCR to.",
}


def _capture(monitor: str):
    try:
        from PIL import ImageGrab
    except ImportError as exc:  # pragma: no cover - Pillow is installed
        raise ToolExecutionError(
            "Pillow is required for screen reading (pip install pillow)") from exc

    desktop.ensure_dpi_awareness()
    try:
        if monitor == "all":
            image = ImageGrab.grab(all_screens=True)
            ox, oy, vw, vh = desktop.virtual_screen()
        else:
            image = ImageGrab.grab(bbox=None, all_screens=False)
            ox, oy = 0, 0
            vw, vh = desktop.screen_size()
    except Exception as exc:  # noqa: BLE001 - OS "no desktop" errors
        raise ToolExecutionError(f"screen capture failed: {exc}") from exc

    width, height = image.size
    sx = (vw / width) if width else 1.0
    sy = (vh / height) if height else 1.0
    return image, (ox, oy, vw, vh), (sx, sy)


def _crop(image, region: dict[str, Any] | None, ox: int, oy: int,
          sx: float, sy: float):
    if not region:
        return image, 0, 0
    try:
        rx = int(region["x"])
        ry = int(region["y"])
        rw = int(region["width"])
        rh = int(region["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolExecutionError("region needs integer x, y, width, height") from exc
    if rw <= 0 or rh <= 0:
        raise ToolExecutionError("region width/height must be positive")

    cx0 = max(0, int(round((rx - ox) / sx)))
    cy0 = max(0, int(round((ry - oy) / sy)))
    cx1 = min(image.width, int(round((rx + rw - ox) / sx)))
    cy1 = min(image.height, int(round((ry + rh - oy) / sy)))
    if cx1 <= cx0 or cy1 <= cy0:
        raise ToolExecutionError("region does not overlap the selected monitor")
    return image.crop((cx0, cy0, cx1, cy1)), cx0, cy0


def _ocr_settings(ctx: ToolContext) -> tuple[str, str, float]:
    vision = getattr(getattr(ctx, "settings", None), "vision", None)
    engine = str(getattr(vision, "ocr_engine", "auto") or "auto")
    language = str(getattr(vision, "ocr_language", "") or "")
    timeout_s = float(getattr(vision, "ocr_timeout_s", 20.0) or 20.0)
    return engine, language, timeout_s


async def _run_ocr(image, ctx: ToolContext) -> OcrResult:
    engine, language, timeout_s = _ocr_settings(ctx)
    try:
        return await recognize(
            image, engine=engine, language=language, timeout_s=timeout_s)
    except ToolExecutionError:
        raise
    except Exception as exc:  # noqa: BLE001 - includes NotConfiguredError
        message = getattr(exc, "message", str(exc))
        raise ToolExecutionError(message) from exc


def _scale_hits(hits: list[dict[str, Any]], *, ox: int, oy: int,
                sx: float, sy: float, crop_x: int, crop_y: int) -> list[dict[str, Any]]:
    scaled: list[dict[str, Any]] = []
    for hit in hits:
        screen_x = ox + (crop_x + float(hit["x"])) * sx
        screen_y = oy + (crop_y + float(hit["y"])) * sy
        screen_w = float(hit["width"]) * sx
        screen_h = float(hit["height"]) * sy
        scaled.append({
            "text": hit["text"],
            "kind": hit["kind"],
            "screen_x": round(screen_x),
            "screen_y": round(screen_y),
            "screen_width": round(screen_w),
            "screen_height": round(screen_h),
            "center": [round(screen_x + screen_w / 2),
                       round(screen_y + screen_h / 2)],
        })
    return scaled


async def _look_at_screen(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    monitor = str(args.get("monitor", "primary")).lower()
    if monitor not in {"primary", "all"}:
        raise ToolExecutionError("monitor must be primary or all")
    try:
        max_chars = int(args.get("max_chars", 4000))
    except (TypeError, ValueError):
        max_chars = 4000
    max_chars = max(200, min(max_chars, 20000))

    image, (ox, oy, _, _), (sx, sy) = _capture(monitor)
    image, crop_x, crop_y = _crop(image, args.get("region"), ox, oy, sx, sy)
    ocr = await _run_ocr(image, ctx)

    text = ocr.text
    truncated = len(text) > max_chars
    data: dict[str, Any] = {
        "text": text[:max_chars],
        "truncated": truncated,
        "engine": ocr.engine,
        "language": ocr.language,
        "monitor": monitor,
        "image_size": [ocr.width, ocr.height],
        "line_count": len(ocr.lines),
    }

    if args.get("save_image"):
        out_dir = ensure_workspace_subdir(ctx.workspace_root or ".", "screenshots")
        filename = f"ocr_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 1_000_000_000:09d}.png"
        path = out_dir / filename
        try:
            await asyncio.to_thread(image.save, str(path), "PNG")
        except OSError as exc:
            raise ToolExecutionError(f"could not save OCR image: {exc}") from exc
        data["image_path"] = str(path)

    return ToolResult.success(data)


async def _find_text(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ToolExecutionError("query is empty")
    monitor = str(args.get("monitor", "primary")).lower()
    if monitor not in {"primary", "all"}:
        raise ToolExecutionError("monitor must be primary or all")
    try:
        limit = int(args.get("max_results", 5))
    except (TypeError, ValueError):
        limit = 5
    limit = max(1, min(limit, 20))

    image, (ox, oy, _, _), (sx, sy) = _capture(monitor)
    image, crop_x, crop_y = _crop(image, args.get("region"), ox, oy, sx, sy)
    ocr = await _run_ocr(image, ctx)
    hits = ocr.find(query, case_sensitive=bool(args.get("case_sensitive")))
    scaled = _scale_hits(
        hits, ox=ox, oy=oy, sx=sx, sy=sy, crop_x=crop_x, crop_y=crop_y)[:limit]
    return ToolResult.success({
        "query": query,
        "found": len(scaled),
        "matches": scaled,
        "engine": ocr.engine,
        "monitor": monitor,
    })


async def _click_text(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ToolExecutionError("query is empty")
    monitor = str(args.get("monitor", "primary")).lower()
    if monitor not in {"primary", "all"}:
        raise ToolExecutionError("monitor must be primary or all")
    button = str(args.get("button", "left")).lower()
    try:
        clicks = int(args.get("clicks", 1))
    except (TypeError, ValueError):
        clicks = 1

    image, (ox, oy, _, _), (sx, sy) = _capture(monitor)
    ocr = await _run_ocr(image, ctx)
    hits = ocr.find(query, case_sensitive=bool(args.get("case_sensitive")))
    if not hits:
        raise ToolExecutionError(f"text {query!r} was not found on screen")

    best = min(hits, key=lambda hit: (float(hit["y"]), float(hit["x"])))
    scaled = _scale_hits(
        [best], ox=ox, oy=oy, sx=sx, sy=sy, crop_x=0, crop_y=0)[0]
    x, y = scaled["center"]
    left, top, width, height = desktop.virtual_screen()
    x = max(left, min(x, left + max(0, width - 1)))
    y = max(top, min(y, top + max(0, height - 1)))
    await asyncio.to_thread(
        desktop.click, x, y, button=button, clicks=max(1, min(clicks, 3)))
    return ToolResult.success({
        "query": query,
        "matched_text": scaled["text"],
        "clicked": [x, y],
        "button": button,
        "clicks": clicks,
    })


_COMMON = {
    "monitor": {"type": "string", "enum": ["primary", "all"],
                "description": "'primary' (default) or all monitors."},
}


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="look_at_screen",
        description=(
            "Capture the screen and read all visible text with OCR. Use this to "
            "understand what is on screen before interacting with it."
        ),
        parameters={
            "type": "object",
            "properties": {
                **_COMMON,
                "region": _REGION_SCHEMA,
                "max_chars": {"type": "integer", "minimum": 200, "maximum": 20000},
                "save_image": {"type": "boolean",
                               "description": "Also save the capture in the workspace."},
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=_look_at_screen,
        permission=PermissionLevel.SYSTEM,
        risk=50,
        requires_confirmation=True,
        timeout_s=40.0,
        tags=["vision", "screen", "privacy"],
    ))

    registry.register(ToolSpec(
        name="find_text_on_screen",
        description=(
            "Locate text on screen with OCR and return physical screen "
            "coordinates (use them with click/move_mouse)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                **_COMMON,
                "region": _REGION_SCHEMA,
                "case_sensitive": {"type": "boolean"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=_find_text,
        permission=PermissionLevel.SYSTEM,
        risk=50,
        requires_confirmation=True,
        timeout_s=40.0,
        tags=["vision", "screen", "privacy"],
    ))

    registry.register(ToolSpec(
        name="click_text_on_screen",
        description=(
            "Find text on screen with OCR and click its center in one step. "
            "Prefer find_text_on_screen + click when you need to inspect first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                **_COMMON,
                "case_sensitive": {"type": "boolean"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=_click_text,
        permission=PermissionLevel.SYSTEM,
        risk=60,
        requires_confirmation=True,
        timeout_s=45.0,
        tags=["vision", "screen", "computer", "privacy"],
    ))
