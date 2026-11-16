"""LLM tools for structured on-screen explanations."""

from __future__ import annotations

from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec
from sakkath.visuals.presenter import VisualPresenter


def register_visual_tools(registry: ToolRegistry, presenter: VisualPresenter) -> None:
    async def show_visual(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            payload = await presenter.show(args)
        except ValueError as exc:
            raise ToolExecutionError(str(exc)) from exc
        return ToolResult.success({
            "id": payload["id"],
            "kind": payload["kind"],
            "title": payload["title"],
            "ttl_s": payload["ttl_s"],
            "message": "Visual explanation displayed in the HUD.",
        })

    async def clear_visual(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        await presenter.clear()
        return ToolResult.success({"cleared": True})

    registry.register(ToolSpec(
        name="show_visual",
        description=(
            "Display a structured visual explanation in the HUD. Use it for "
            "concepts, processes, comparisons, timelines, data, diagrams, "
            "quizzes and images. The visual is rendered as safe text/cards and "
            "SVG, not HTML. Pick one kind and supply its fields: card -> text or "
            "bullets; steps -> steps[{title,text}]; timeline -> events[{when,text}]; "
            "bars -> bars[{label,value}]; table -> columns[] + rows[][]; "
            "compare -> left/right {title,items}; formula -> expression; "
            "diagram -> nodes[{id,title,text}] + edges[{from,to,label}]; "
            "quiz -> question + options[{text,correct}] + explanation; "
            "image -> url (http/https) + alt. Keep the chat reply to one short "
            "takeaway instead of repeating the visual. Set ttl_s=0 to keep it "
            "until dismissed."
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["card", "steps", "timeline", "bars", "table",
                             "compare", "formula", "diagram", "quiz", "image"],
                },
                "title": {"type": "string", "minLength": 1, "maxLength": 100},
                "subtitle": {"type": "string", "maxLength": 180},
                "text": {"type": "string", "maxLength": 1200},
                "bullets": {
                    "type": "array", "maxItems": 10,
                    "items": {"type": "string", "minLength": 1, "maxLength": 240},
                },
                "steps": {
                    "type": "array", "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "maxLength": 80},
                            "text": {"type": "string", "maxLength": 300},
                        },
                        "additionalProperties": False,
                    },
                },
                "events": {
                    "type": "array", "maxItems": 14,
                    "items": {
                        "type": "object",
                        "properties": {
                            "when": {"type": "string", "maxLength": 60},
                            "text": {"type": "string", "maxLength": 240},
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
                "bars": {
                    "type": "array", "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "maxLength": 60},
                            "value": {"type": "number"},
                        },
                        "required": ["label", "value"],
                        "additionalProperties": False,
                    },
                },
                "columns": {
                    "type": "array", "maxItems": 6,
                    "items": {"type": "string", "minLength": 1, "maxLength": 60},
                },
                "rows": {
                    "type": "array", "maxItems": 20,
                    "items": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 120},
                    },
                },
                "left": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "maxLength": 60},
                        "items": {
                            "type": "array", "maxItems": 8,
                            "items": {"type": "string", "maxLength": 180},
                        },
                    },
                    "required": ["items"],
                    "additionalProperties": False,
                },
                "right": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "maxLength": 60},
                        "items": {
                            "type": "array", "maxItems": 8,
                            "items": {"type": "string", "maxLength": 180},
                        },
                    },
                    "required": ["items"],
                    "additionalProperties": False,
                },
                "expression": {"type": "string", "maxLength": 300},
                "nodes": {
                    "type": "array", "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "minLength": 1, "maxLength": 40},
                            "title": {"type": "string", "minLength": 1, "maxLength": 80},
                            "text": {"type": "string", "maxLength": 240},
                        },
                        "required": ["id", "title"],
                        "additionalProperties": False,
                    },
                },
                "edges": {
                    "type": "array", "maxItems": 24,
                    "items": {
                        "type": "object",
                        "properties": {
                            "from": {"type": "string", "maxLength": 40},
                            "to": {"type": "string", "maxLength": 40},
                            "label": {"type": "string", "maxLength": 40},
                        },
                        "required": ["from", "to"],
                        "additionalProperties": False,
                    },
                },
                "question": {"type": "string", "maxLength": 300},
                "options": {
                    "type": "array", "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "minLength": 1, "maxLength": 200},
                            "correct": {"type": "boolean"},
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
                "explanation": {"type": "string", "maxLength": 600},
                "url": {"type": "string", "maxLength": 2048},
                "alt": {"type": "string", "maxLength": 180},
                "credit": {"type": "string", "maxLength": 180},
                "caption": {"type": "string", "maxLength": 300},
                "ttl_s": {"type": "integer", "minimum": 0, "maximum": 600},
            },
            "required": ["kind", "title"],
            "additionalProperties": False,
        },
        handler=show_visual,
        permission=PermissionLevel.READ,
        risk=5,
        requires_confirmation=False,
        timeout_s=5.0,
        tags=["ui", "visuals", "explanation"],
    ))

    registry.register(ToolSpec(
        name="clear_visual",
        description="Dismiss the current visual explanation from the HUD.",
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        handler=clear_visual,
        permission=PermissionLevel.READ,
        risk=1,
        requires_confirmation=False,
        timeout_s=5.0,
        tags=["ui", "visuals"],
    ))
