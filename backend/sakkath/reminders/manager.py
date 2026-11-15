"""Reminder façade: validation, persistence and bus events."""

from __future__ import annotations

from datetime import datetime

from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.logging_setup import get_logger
from sakkath.reminders.model import (
    REPEAT_DAILY,
    REPEAT_INTERVAL,
    REPEAT_MODES,
    REPEAT_NONE,
    REPEAT_WEEKDAYS,
    STATUS_DONE,
    STATUS_PENDING,
    Reminder,
    iso_local,
)
from sakkath.reminders.parser import next_due_after, parse_when
from sakkath.reminders.store import ReminderStore, new_reminder_id, now_ts

log = get_logger("reminders")


def _normalize_time_of_day(value: str) -> str:
    try:
        hour, minute = (int(part) for part in str(value).strip().split(":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("time_of_day must look like 'HH:MM'") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("time_of_day must be a valid 24-hour clock value")
    return f"{hour:02d}:{minute:02d}"


class ReminderManager:
    def __init__(self, store: ReminderStore, bus: EventBus, settings) -> None:
        self.store = store
        self.bus = bus
        self.settings = settings
        self._max_active = int(getattr(settings, "max_active", 500))

    async def startup(self) -> None:
        await self.store.initialize()

    async def shutdown(self) -> None:
        await self.store.close()

    # ----------------------------------------------------------------- create
    async def create(
        self,
        text: str,
        *,
        when: str | None = None,
        due_ts: float | None = None,
        repeat: str | None = None,
        interval_s: int | None = None,
        time_of_day: str | None = None,
        source: str = "user",
    ) -> Reminder:
        text = (text or "").strip()
        if not text:
            raise ValueError("reminder text is empty")
        text = text[:500]

        parsed_repeat = REPEAT_NONE
        parsed_interval: int | None = None
        parsed_tod: str | None = None
        if due_ts is None:
            if not when:
                raise ValueError("when is required")
            parsed = parse_when(when)
            due_ts = parsed.due_ts
            parsed_repeat = parsed.repeat
            parsed_interval = parsed.interval_s
            parsed_tod = parsed.time_of_day

        mode = (repeat or parsed_repeat or REPEAT_NONE).strip().lower()
        if mode not in REPEAT_MODES:
            raise ValueError(f"repeat must be one of {', '.join(REPEAT_MODES)}")

        every = interval_s if interval_s is not None else parsed_interval
        tod = time_of_day or parsed_tod

        if mode == REPEAT_INTERVAL:
            every = int(every or 3600)
            if every < 1:
                raise ValueError("interval must be at least 1 second")
            if due_ts is None:
                due_ts = now_ts() + every
            tod = None
        elif mode in (REPEAT_DAILY, REPEAT_WEEKDAYS):
            if tod is None:
                moment = datetime.fromtimestamp(due_ts)
                tod = f"{moment.hour:02d}:{moment.minute:02d}"
            tod = _normalize_time_of_day(tod)
            every = None
        else:
            mode = REPEAT_NONE
            every = None
            tod = None

        active = await self.store.active_count()
        if active >= self._max_active:
            raise ValueError(
                f"too many active reminders (limit {self._max_active}); "
                "cancel or complete some first")

        reminder = Reminder(
            id=new_reminder_id(),
            text=text,
            due_ts=float(due_ts),
            created_ts=now_ts(),
            repeat=mode,
            interval_s=every,
            time_of_day=tod,
            status=STATUS_PENDING,
            source=source,
        )
        await self.store.add(reminder)
        await self.bus.publish(
            Topics.REMINDER_CREATED,
            {"reminder": reminder.to_dict()},
            source="reminders",
        )
        log.info("reminder created", extra={
            "id": reminder.id,
            "due": iso_local(reminder.due_ts),
            "repeat": reminder.repeat,
        })
        return reminder

    # ------------------------------------------------------------------- read
    async def get(self, reminder_id: str) -> Reminder | None:
        return await self.store.get(reminder_id)

    async def list(self, status: str = STATUS_PENDING,
                   limit: int = 50) -> list[Reminder]:
        status = (status or STATUS_PENDING).strip().lower()
        filter_status = None if status == "all" else status
        return await self.store.list(filter_status, limit=max(1, min(limit, 200)))

    async def due(self, at: float | None = None) -> list[Reminder]:
        return await self.store.due(at if at is not None else now_ts())

    # ---------------------------------------------------------------- actions
    async def cancel(self, reminder_id: str) -> bool:
        reminder = await self.store.get(reminder_id)
        if reminder is None:
            return False
        changed = await self.store.cancel(reminder_id)
        if changed:
            await self.bus.publish(
                Topics.REMINDER_CANCELLED,
                {"reminder": reminder.to_dict()},
                source="reminders",
            )
        return changed

    async def complete(self, reminder_id: str) -> bool:
        reminder = await self.store.get(reminder_id)
        if reminder is None:
            return False
        changed = await self.store.complete(reminder_id)
        if changed:
            data = reminder.to_dict()
            data["status"] = STATUS_DONE
            await self.bus.publish(
                Topics.REMINDER_CANCELLED,
                {"reminder": data, "completed": True},
                source="reminders",
            )
        return changed

    async def snooze(self, reminder_id: str, minutes: int = 5) -> Reminder | None:
        minutes = max(1, min(int(minutes), 7 * 24 * 60))
        reminder = await self.store.get(reminder_id)
        if reminder is None or reminder.status != STATUS_PENDING:
            return None
        new_due = now_ts() + minutes * 60
        if not await self.store.snooze(reminder_id, new_due):
            return None
        reminder.due_ts = new_due
        await self.bus.publish(
            Topics.REMINDER_SNOOZED,
            {"reminder": reminder.to_dict(), "minutes": minutes},
            source="reminders",
        )
        return reminder

    async def fire(self, reminder: Reminder) -> float | None:
        """Persist a firing and publish the event; return the next due time."""
        fired_at = now_ts()
        next_due = next_due_after(
            repeat=reminder.repeat,
            interval_s=reminder.interval_s,
            time_of_day=reminder.time_of_day,
            last_due_ts=reminder.due_ts,
            now_ts=fired_at,
        )
        await self.store.record_fire(
            reminder.id, fired_ts=fired_at, next_due_ts=next_due)
        payload = reminder.to_dict()
        payload["fired_ts"] = fired_at
        if next_due is not None:
            payload["due_ts"] = next_due
            payload["due_iso"] = iso_local(next_due)
        await self.bus.publish(
            Topics.REMINDER_FIRED,
            {"reminder": payload, "next_due_ts": next_due},
            source="reminders",
        )
        return next_due

    # ----------------------------------------------------------------- prompt
    async def upcoming_text(self, limit: int = 5) -> str:
        try:
            reminders = await self.list(STATUS_PENDING, limit=limit)
        except Exception:  # pragma: no cover - prompt must never fail
            log.warning("could not load reminders for prompt", exc_info=True)
            return ""
        if not reminders:
            return ""
        lines = []
        for reminder in reminders:
            suffix = ""
            if reminder.repeat == REPEAT_INTERVAL and reminder.interval_s:
                suffix = f" (every {reminder.interval_s}s)"
            elif reminder.repeat == REPEAT_WEEKDAYS:
                suffix = f" (weekdays at {reminder.time_of_day})"
            elif reminder.repeat == REPEAT_DAILY:
                suffix = f" (daily at {reminder.time_of_day})"
            lines.append(
                f"- id={reminder.id} due={iso_local(reminder.due_ts)} "
                f"text={reminder.text!r}{suffix}")
        return "\n".join(lines)
