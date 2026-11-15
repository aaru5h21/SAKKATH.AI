"""Reminder data model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

REPEAT_NONE = "none"
REPEAT_INTERVAL = "interval"
REPEAT_DAILY = "daily"
REPEAT_WEEKDAYS = "weekdays"

REPEAT_MODES = (REPEAT_NONE, REPEAT_INTERVAL, REPEAT_DAILY, REPEAT_WEEKDAYS)

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_CANCELLED = "cancelled"


def iso_local(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def repeat_label(reminder: "Reminder") -> str:
    if reminder.repeat == REPEAT_INTERVAL and reminder.interval_s:
        minutes = reminder.interval_s / 60
        if minutes >= 60 and minutes % 60 == 0:
            return f"every {int(minutes // 60)}h"
        return f"every {int(minutes)}m"
    if reminder.repeat == REPEAT_DAILY:
        return f"daily at {reminder.time_of_day or '09:00'}"
    if reminder.repeat == REPEAT_WEEKDAYS:
        return f"weekdays at {reminder.time_of_day or '09:00'}"
    return "once"


@dataclass(slots=True)
class Reminder:
    id: str
    text: str
    due_ts: float
    created_ts: float
    repeat: str = REPEAT_NONE
    interval_s: int | None = None
    time_of_day: str | None = None
    status: str = STATUS_PENDING
    fired_ts: float | None = None
    last_fired_ts: float | None = None
    source: str = "user"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "due_ts": self.due_ts,
            "due_iso": iso_local(self.due_ts),
            "created_ts": self.created_ts,
            "repeat": self.repeat,
            "interval_s": self.interval_s,
            "time_of_day": self.time_of_day,
            "status": self.status,
            "fired_ts": self.fired_ts,
            "last_fired_ts": self.last_fired_ts,
            "source": self.source,
        }
