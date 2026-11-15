"""Reminder tools, registered by the composition root."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.reminders.manager import ReminderManager
from sakkath.reminders.model import repeat_label
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec


def _summary(reminder) -> dict[str, Any]:
    data = reminder.to_dict()
    data["repeat_label"] = repeat_label(reminder)
    return data


def register_reminder_tools(registry: ToolRegistry, manager: ReminderManager) -> None:
    async def set_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        text = str(args.get("text", "")).strip()
        if not text:
            raise ToolExecutionError("text is empty")

        due_ts: float | None = None
        due_iso = str(args.get("due_iso", "") or "").strip()
        if due_iso:
            try:
                candidate = due_iso.replace("Z", "+00:00")
                due_ts = datetime.fromisoformat(candidate).timestamp()
            except ValueError as exc:
                raise ToolExecutionError(
                    "due_iso must be ISO 8601, e.g. 2026-11-15T09:00:00") from exc

        when = str(args.get("when", "") or "").strip() or None
        repeat = str(args.get("repeat", "") or "").strip().lower() or None
        time_of_day = str(args.get("time_of_day", "") or "").strip() or None

        interval_s: int | None = None
        interval_minutes = args.get("interval_minutes")
        if interval_minutes is not None:
            try:
                interval_s = int(float(interval_minutes) * 60)
            except (TypeError, ValueError) as exc:
                raise ToolExecutionError("interval_minutes must be a number") from exc

        try:
            reminder = await manager.create(
                text,
                when=when,
                due_ts=due_ts,
                repeat=repeat,
                interval_s=interval_s,
                time_of_day=time_of_day,
                source=ctx.initiated_by,
            )
        except ValueError as exc:
            raise ToolExecutionError(str(exc)) from exc

        return ToolResult.success({
            "reminder": _summary(reminder),
            "message": f"Reminder set for {reminder.to_dict()['due_iso']}.",
        })

    async def list_reminders(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        status = str(args.get("status", "pending") or "pending").lower()
        if status not in {"pending", "done", "cancelled", "all"}:
            raise ToolExecutionError("status must be pending, done, cancelled or all")
        try:
            limit = int(args.get("limit", 20))
        except (TypeError, ValueError):
            limit = 20
        reminders = await manager.list(status, limit=limit)
        return ToolResult.success({
            "count": len(reminders),
            "reminders": [_summary(reminder) for reminder in reminders],
        })

    async def cancel_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        reminder_id = str(args.get("id", "")).strip()
        if not reminder_id:
            raise ToolExecutionError("id is required")
        ok = await manager.cancel(reminder_id)
        if not ok:
            raise ToolExecutionError(f"no pending reminder with id {reminder_id!r}")
        return ToolResult.success({"id": reminder_id, "cancelled": True})

    async def complete_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        reminder_id = str(args.get("id", "")).strip()
        if not reminder_id:
            raise ToolExecutionError("id is required")
        ok = await manager.complete(reminder_id)
        if not ok:
            raise ToolExecutionError(f"no pending reminder with id {reminder_id!r}")
        return ToolResult.success({"id": reminder_id, "completed": True})

    async def snooze_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        reminder_id = str(args.get("id", "")).strip()
        if not reminder_id:
            raise ToolExecutionError("id is required")
        try:
            minutes = int(args.get("minutes", 5))
        except (TypeError, ValueError) as exc:
            raise ToolExecutionError("minutes must be an integer") from exc
        if not 1 <= minutes <= 7 * 24 * 60:
            raise ToolExecutionError("minutes must be between 1 and 10080")
        reminder = await manager.snooze(reminder_id, minutes)
        if reminder is None:
            raise ToolExecutionError(f"no pending reminder with id {reminder_id!r}")
        return ToolResult.success({
            "reminder": _summary(reminder),
            "message": f"Snoozed for {minutes} minutes.",
        })

    registry.register(ToolSpec(
        name="set_reminder",
        description=(
            "Create an alarm/reminder that will be announced at the given time. "
            "Prefer 'when' as natural language (e.g. 'in 10 minutes', "
            "'tomorrow at 09:00', 'every weekday at 08:30', 'every 2 hours'). "
            "For repeating reminders also set repeat and, for interval mode, "
            "interval_minutes. If you already computed an absolute local time, "
            "pass due_iso instead."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 500,
                         "description": "What to remind the user about."},
                "when": {"type": "string", "maxLength": 120,
                         "description": "Natural-language time, e.g. 'in 10 minutes'."},
                "due_iso": {"type": "string", "maxLength": 40,
                            "description": "Absolute local ISO 8601 time (optional)."},
                "repeat": {"type": "string",
                           "enum": ["none", "interval", "daily", "weekdays"],
                           "description": "Repeat mode (default none)."},
                "interval_minutes": {"type": "integer", "minimum": 1,
                                     "maximum": 525600,
                                     "description": "Minutes between firings when repeat=interval."},
                "time_of_day": {"type": "string", "pattern": r"^\d{1,2}:\d{2}$",
                                "description": "HH:MM local time for daily/weekdays."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        handler=set_reminder,
        permission=PermissionLevel.SYSTEM,
        risk=30,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["reminders", "scheduling"],
    ))

    registry.register(ToolSpec(
        name="list_reminders",
        description="List scheduled reminders with their ids and due times.",
        parameters={
            "type": "object",
            "properties": {
                "status": {"type": "string",
                           "enum": ["pending", "done", "cancelled", "all"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=list_reminders,
        permission=PermissionLevel.READ,
        risk=10,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["reminders"],
    ))

    registry.register(ToolSpec(
        name="cancel_reminder",
        description="Cancel a pending reminder by id (it will never fire).",
        parameters={
            "type": "object",
            "properties": {"id": {"type": "string", "minLength": 4, "maxLength": 64}},
            "required": ["id"],
            "additionalProperties": False,
        },
        handler=cancel_reminder,
        permission=PermissionLevel.SYSTEM,
        risk=30,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["reminders"],
    ))

    registry.register(ToolSpec(
        name="complete_reminder",
        description="Mark a pending reminder as done so it stops recurring.",
        parameters={
            "type": "object",
            "properties": {"id": {"type": "string", "minLength": 4, "maxLength": 64}},
            "required": ["id"],
            "additionalProperties": False,
        },
        handler=complete_reminder,
        permission=PermissionLevel.SYSTEM,
        risk=20,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["reminders"],
    ))

    registry.register(ToolSpec(
        name="snooze_reminder",
        description="Delay a pending reminder by a number of minutes (default 5).",
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "minLength": 4, "maxLength": 64},
                "minutes": {"type": "integer", "minimum": 1, "maximum": 10080},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        handler=snooze_reminder,
        permission=PermissionLevel.SYSTEM,
        risk=20,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["reminders"],
    ))
