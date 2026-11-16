"""Visual payload validation and publication."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlparse

from sakkath.events.bus import EventBus
from sakkath.events.types import Topics

VISUAL_KINDS = (
    "card",
    "steps",
    "timeline",
    "bars",
    "table",
    "compare",
    "formula",
    "diagram",
    "quiz",
    "image",
)

MAX_TTL_S = 600
DEFAULT_TTL_S = 90


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _text_list(value: Any, max_items: int, limit: int) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value[:max_items]:
        text = _text(item, limit)
        if text:
            out.append(text)
    return out


def _objects(value: Any, max_items: int) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value[:max_items] if isinstance(item, dict)]


def _bars(value: Any) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    for item in _objects(value, 12):
        label = _text(item.get("label"), 60)
        try:
            number = float(item.get("value"))
        except (TypeError, ValueError):
            continue
        if label:
            bars.append({"label": label, "value": round(number, 4)})
    return bars


def _rows(value: Any, columns: int) -> list[list[str]]:
    if not isinstance(value, (list, tuple)):
        return []
    rows: list[list[str]] = []
    for raw in value[:20]:
        if not isinstance(raw, (list, tuple)):
            continue
        cells = [_text(cell, 120) for cell in raw[:columns]]
        cells.extend([""] * (columns - len(cells)))
        if any(cells):
            rows.append(cells)
    return rows


def _side(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    title = _text(value.get("title"), 60)
    items = _text_list(value.get("items"), 8, 180)
    if not title and not items:
        return None
    return {"title": title or "Option", "items": items}


def _diagram_nodes(value: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in _objects(value, 12):
        raw_id = _text(item.get("id"), 40)
        title = _text(item.get("title"), 80)
        detail = _text(item.get("text"), 240)
        if not raw_id or not title:
            continue
        node_id = raw_id.lower().replace(" ", "-")
        if node_id in seen:
            continue
        seen.add(node_id)
        nodes.append({"id": node_id, "title": title, "text": detail})
    return nodes


def _edges(value: Any, node_ids: set[str]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for item in _objects(value, 24):
        source = _text(item.get("from"), 40).lower().replace(" ", "-")
        target = _text(item.get("to"), 40).lower().replace(" ", "-")
        label = _text(item.get("label"), 40)
        if not source or not target or source == target:
            continue
        if source not in node_ids or target not in node_ids:
            continue
        edges.append({"from": source, "to": target, "label": label})
    return edges


def _quiz_options(value: Any) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    for item in _objects(value, 6):
        text = _text(item.get("text"), 200)
        if text:
            options.append({"text": text, "correct": bool(item.get("correct"))})
    return options


def _image_url(value: Any) -> str:
    url = _text(value, 2048)
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return url


def build_visual(args: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a ``show_visual`` tool call.

    Raises:
        ValueError: if the required content for the selected kind is missing.
    """

    title = _text(args.get("title"), 100)
    if not title:
        raise ValueError("title is required")

    kind = _text(args.get("kind"), 20).lower()
    if kind not in VISUAL_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(VISUAL_KINDS)}")

    try:
        ttl_s = int(args.get("ttl_s", DEFAULT_TTL_S))
    except (TypeError, ValueError):
        ttl_s = DEFAULT_TTL_S
    ttl_s = max(0, min(MAX_TTL_S, ttl_s))

    payload: dict[str, Any] = {
        "action": "show",
        "id": uuid.uuid4().hex[:10],
        "kind": kind,
        "title": title,
        "subtitle": _text(args.get("subtitle"), 180),
        "ttl_s": ttl_s,
    }

    if kind == "card":
        text = _text(args.get("text"), 1200)
        bullets = _text_list(args.get("bullets"), 10, 240)
        if not text and not bullets:
            raise ValueError("card requires text or bullets")
        payload.update(text=text, bullets=bullets,
                       caption=_text(args.get("caption"), 300))

    elif kind == "steps":
        steps = []
        for item in _objects(args.get("steps"), 10):
            step_title = _text(item.get("title"), 80)
            step_text = _text(item.get("text"), 300)
            if step_title or step_text:
                steps.append({"title": step_title, "text": step_text})
        if not steps:
            raise ValueError("steps requires a non-empty steps array")
        payload["steps"] = steps

    elif kind == "timeline":
        events = []
        for item in _objects(args.get("events"), 14):
            when = _text(item.get("when"), 60)
            what = _text(item.get("text"), 240)
            if what:
                events.append({"when": when, "text": what})
        if not events:
            raise ValueError("timeline requires a non-empty events array")
        payload["events"] = events

    elif kind == "bars":
        bars = _bars(args.get("bars"))
        if not bars:
            raise ValueError("bars requires a non-empty bars array")
        payload["bars"] = bars

    elif kind == "table":
        columns = _text_list(args.get("columns"), 6, 60)
        if not columns:
            raise ValueError("table requires a non-empty columns array")
        rows = _rows(args.get("rows"), len(columns))
        if not rows:
            raise ValueError("table requires a non-empty rows array")
        payload.update(columns=columns, rows=rows)

    elif kind == "compare":
        left = _side(args.get("left"))
        right = _side(args.get("right"))
        if left is None or right is None:
            raise ValueError("compare requires left and right objects with items")
        payload.update(left=left, right=right)

    elif kind == "formula":
        expression = _text(args.get("expression"), 300)
        if not expression:
            raise ValueError("formula requires an expression")
        payload.update(
            expression=expression,
            text=_text(args.get("text"), 800),
            caption=_text(args.get("caption"), 300),
        )

    elif kind == "diagram":
        nodes = _diagram_nodes(args.get("nodes"))
        if not nodes:
            raise ValueError("diagram requires a non-empty nodes array")
        edges = _edges(args.get("edges"), {item["id"] for item in nodes})
        payload.update(nodes=nodes, edges=edges,
                       caption=_text(args.get("caption"), 300))

    elif kind == "quiz":
        question = _text(args.get("question"), 300)
        options = _quiz_options(args.get("options"))
        if not question:
            raise ValueError("quiz requires a question")
        if len(options) < 2:
            raise ValueError("quiz requires at least two options")
        if not any(option["correct"] for option in options):
            raise ValueError("quiz requires one correct option")
        payload.update(
            question=question,
            options=options,
            explanation=_text(args.get("explanation"), 600),
        )

    elif kind == "image":
        url = _image_url(args.get("url"))
        if not url:
            raise ValueError("image requires an http(s) url")
        payload.update(
            url=url,
            alt=_text(args.get("alt"), 180),
            credit=_text(args.get("credit"), 180),
            caption=_text(args.get("caption"), 300),
        )

    return payload


class VisualPresenter:
    """Publishes normalized visuals to every connected HUD."""

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self.current: dict[str, Any] | None = None

    async def show(self, args: dict[str, Any]) -> dict[str, Any]:
        payload = build_visual(args)
        self.current = payload
        await self._bus.publish(Topics.UI_VISUAL, payload, source="visuals")
        return payload

    async def clear(self) -> None:
        self.current = None
        await self._bus.publish(
            Topics.UI_VISUAL, {"action": "clear"}, source="visuals")
