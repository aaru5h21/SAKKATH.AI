"""Capture a user-selected screen region and read it with OCR."""

from __future__ import annotations

import asyncio
from typing import Any

from sakkath.desktop.uia import UIAReader
from sakkath.tools.builtin import screen_vision
from sakkath.vision.ocr import recognize


async def read_region(settings: Any, region: dict[str, Any],
                      uia: UIAReader | None = None,
                      max_chars: int = 6000) -> dict[str, Any]:
    try:
        image, (ox, oy, _vw, _vh), (sx, sy) = await asyncio.to_thread(
            screen_vision._capture, "all")
        crop, _crop_x, _crop_y = await asyncio.to_thread(
            screen_vision._crop, image, region, ox, oy, sx, sy)
    except Exception as exc:
        return {"ok": False, "error": str(getattr(exc, "message", exc))}

    vision = getattr(settings, "vision", None)
    engine = str(getattr(vision, "ocr_engine", "auto") or "auto")
    language = str(getattr(vision, "ocr_language", "") or "")
    timeout_s = float(getattr(vision, "ocr_timeout_s", 20.0) or 20.0)
    try:
        ocr = await recognize(crop, engine=engine, language=language,
                              timeout_s=timeout_s)
    except Exception as exc:
        return {"ok": False, "error": str(getattr(exc, "message", exc))}

    text = ocr.text.strip()
    uia_elements: list[dict[str, Any]] = []
    if uia is not None and uia.available:
        try:
            elements = await asyncio.to_thread(uia.tree, 20)
            uia_elements = [
                item for item in elements
                if _overlaps(region, item) and not item.get("offscreen")
            ][:12]
        except Exception:
            uia_elements = []
    return {
        "ok": True,
        "text": text[:max_chars],
        "truncated": len(text) > max_chars,
        "engine": ocr.engine,
        "language": ocr.language,
        "image_size": [ocr.width, ocr.height],
        "line_count": len(ocr.lines),
        "uia_elements": uia_elements,
    }


def _overlaps(region: dict[str, Any], item: dict[str, Any]) -> bool:
    left = float(region.get("x", 0))
    top = float(region.get("y", 0))
    right = left + float(region.get("width", 0))
    bottom = top + float(region.get("height", 0))
    item_right = float(item.get("x", 0)) + float(item.get("width", 0))
    item_bottom = float(item.get("y", 0)) + float(item.get("height", 0))
    return not (
        item_right < left or item.get("x", 0) > right
        or item_bottom < top or item.get("y", 0) > bottom
    )
