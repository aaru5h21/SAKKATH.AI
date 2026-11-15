"""Natural-language "when" parsing for reminders.

The parser is deliberately small and deterministic — it never guesses wildly,
it either returns a concrete local timestamp or raises ``ValueError`` with a
hint the model can act on (e.g. asking the user to be more specific).

Supported forms::

    in 10 minutes              tomorrow at 09:30
    in 2 hours                 today at 18:00
    every 30 minutes           at 7pm / 19:30 / noon / midnight
    every 2 hours              daily at 08:00 / every day at 8
    every weekday at 09:00     weekdays at 9am
    2026-11-15T09:00:00        2026-11-15 at 09:00
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sakkath.reminders.model import (
    REPEAT_DAILY,
    REPEAT_INTERVAL,
    REPEAT_NONE,
    REPEAT_WEEKDAYS,
    REPEAT_MODES,
)

_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "wk": 604800, "week": 604800, "weeks": 604800,
}

_UNIT = r"(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w)"
_EVERY_DURATION_RE = re.compile(rf"\bevery\s+(\d+(?:\.\d+)?)\s*{_UNIT}\b", re.I)
_EVERY_UNIT_RE = re.compile(r"\bevery\s+(second|minute|hour|day|week)\b", re.I)
_IN_RE = re.compile(rf"\bin\s+(\d+(?:\.\d+)?)\s*{_UNIT}\b", re.I)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_CLOCK_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)
_AT_CLOCK_RE = re.compile(r"\b(?:at|@)\s*(\d{1,2}):(\d{2})\b", re.I)
_AT_HOUR_RE = re.compile(r"\b(?:at|@)\s*(\d{1,2})\b", re.I)
_BARE_CLOCK_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")

_WEEKDAY_RE = re.compile(r"\b(?:every\s+)?weekdays?\b|\b(?:every\s+)?weekday\b", re.I)
_DAILY_RE = re.compile(r"\b(?:every\s+day|daily|each\s+day)\b", re.I)
_PERIOD_RE = re.compile(r"\b(?:every\s+)?(morning|afternoon|evening|night)\b", re.I)
_PERIOD_HOURS = {"morning": 9, "afternoon": 14, "evening": 18, "night": 21}


@dataclass(slots=True)
class ParsedWhen:
    due_ts: float
    repeat: str = REPEAT_NONE
    interval_s: int | None = None
    time_of_day: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "due_ts": self.due_ts,
            "repeat": self.repeat,
            "interval_s": self.interval_s,
            "time_of_day": self.time_of_day,
        }


def _normalize(text: str) -> str:
    low = text.strip().lower()
    low = re.sub(r"\bhalf\s+an?\s+hour\b", "30 minutes", low)
    low = re.sub(r"\bhalf\s+an?\s+day\b", "12 hours", low)
    low = re.sub(
        rf"\b(?:an?|one)\s+(second|minute|hour|day|week)s?\b",
        lambda m: f"1 {m.group(1)}",
        low,
    )
    return low


def _unit_seconds(amount: str, unit: str) -> int:
    seconds = _UNIT_SECONDS.get(unit.lower())
    if seconds is None:
        raise ValueError(f"unknown time unit: {unit!r}")
    return max(1, int(round(float(amount) * seconds)))


def _validate_clock(hour: int, minute: int) -> tuple[int, int]:
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("time must be a valid 24-hour clock value")
    return hour, minute


def _time_from_text(low: str) -> tuple[int, int] | None:
    if re.search(r"\bnoon\b", low):
        return 12, 0
    if re.search(r"\bmidnight\b", low):
        return 0, 0

    match = _CLOCK_RE.search(low)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        if not 1 <= hour <= 12:
            raise ValueError("12-hour clock hour must be between 1 and 12")
        if hour == 12:
            hour = 0
        if match.group(3).lower() == "pm":
            hour += 12
        return _validate_clock(hour, minute)

    match = _AT_CLOCK_RE.search(low)
    if match:
        return _validate_clock(int(match.group(1)), int(match.group(2)))

    match = _AT_HOUR_RE.search(low)
    if match:
        return _validate_clock(int(match.group(1)), 0)

    match = _BARE_CLOCK_RE.search(low)
    if match:
        return _validate_clock(int(match.group(1)), int(match.group(2)))
    return None


def _iso_datetime(raw: str) -> datetime | None:
    candidate = raw.strip().replace(" at ", " ")
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed


def _date_from_text(low: str) -> tuple[date, bool] | None:
    """Return (date, was_explicit) relative to today, or None."""
    if "day after tomorrow" in low:
        return date.today() + timedelta(days=2), True
    if re.search(r"\btomorrow\b", low):
        return date.today() + timedelta(days=1), True
    if re.search(r"\b(?:today|tonight)\b", low):
        return date.today(), True
    match = _ISO_DATE_RE.search(low)
    if match:
        try:
            return datetime.strptime(match.group(1), "%Y-%m-%d").date(), True
        except ValueError as exc:
            raise ValueError("invalid ISO date") from exc
    return None


def _extract_repeat(low: str) -> tuple[str, int | None, bool]:
    """Return (repeat, interval_s, matched)."""
    if _WEEKDAY_RE.search(low):
        return REPEAT_WEEKDAYS, None, True
    if _DAILY_RE.search(low):
        return REPEAT_DAILY, None, True
    if re.search(r"\bhourly\b", low):
        return REPEAT_INTERVAL, 3600, True
    match = _EVERY_DURATION_RE.search(low)
    if match:
        seconds = _unit_seconds(match.group(1), match.group(2))
        if seconds >= 7 * 86400 and match.group(2).lower().startswith("w"):
            return REPEAT_INTERVAL, 604800, True
        return REPEAT_INTERVAL, seconds, True
    match = _EVERY_UNIT_RE.search(low)
    if match:
        return REPEAT_INTERVAL, _UNIT_SECONDS[match.group(1)], True
    period = _PERIOD_RE.search(low)
    if period:
        return REPEAT_DAILY, None, True
    return REPEAT_NONE, None, False


def _next_recurring_at(now: datetime, hour: int, minute: int,
                       *, weekdays: bool) -> datetime:
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    if weekdays:
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
    return candidate


def parse_when(value: str, now: datetime | None = None) -> ParsedWhen:
    """Parse a natural-language time expression into a concrete timestamp."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("when is required (e.g. 'in 10 minutes', 'tomorrow at 9')")
    raw = value.strip()
    now = now or datetime.now()

    iso = _iso_datetime(raw)
    if iso is not None:
        if _ISO_DATE_RE.fullmatch(raw) and iso.hour == 0 and iso.minute == 0:
            iso = iso.replace(hour=9)
        return ParsedWhen(due_ts=iso.timestamp())

    low = _normalize(raw)
    repeat, interval_s, _ = _extract_repeat(low)
    tod = _time_from_text(low)

    if repeat == REPEAT_INTERVAL:
        interval = interval_s or 3600
        return ParsedWhen(
            due_ts=(now + timedelta(seconds=interval)).timestamp(),
            repeat=repeat,
            interval_s=interval,
        )

    if repeat in (REPEAT_DAILY, REPEAT_WEEKDAYS):
        if tod is None:
            period = _PERIOD_RE.search(low)
            hour = _PERIOD_HOURS.get(period.group(1).lower(), 9) if period else 9
            tod = (hour, 0)
        due = _next_recurring_at(
            now, tod[0], tod[1], weekdays=(repeat == REPEAT_WEEKDAYS))
        return ParsedWhen(
            due_ts=due.timestamp(),
            repeat=repeat,
            time_of_day=f"{tod[0]:02d}:{tod[1]:02d}",
        )

    match = _IN_RE.search(low)
    if match:
        seconds = _unit_seconds(match.group(1), match.group(2))
        return ParsedWhen(due_ts=(now + timedelta(seconds=seconds)).timestamp())

    explicit = _date_from_text(low)
    if explicit is not None:
        day, _ = explicit
        hour, minute = tod if tod is not None else (9, 0)
        due = datetime.combine(day, time(hour, minute))
        if due <= now:
            if re.search(r"\b(?:today|tonight)\b", low):
                raise ValueError("that time has already passed today")
            due += timedelta(days=1)
        return ParsedWhen(due_ts=due.timestamp())

    if tod is not None:
        due = now.replace(hour=tod[0], minute=tod[1], second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        return ParsedWhen(due_ts=due.timestamp())

    raise ValueError(
        "could not understand the time; try 'in 10 minutes', "
        "'tomorrow at 09:00' or 'daily at 08:00'")


def next_due_after(*, repeat: str, interval_s: int | None,
                   time_of_day: str | None, last_due_ts: float,
                   now_ts: float) -> float | None:
    """Compute the following due time for a repeating reminder (or None)."""
    if repeat not in REPEAT_MODES or repeat == REPEAT_NONE:
        return None
    if repeat == REPEAT_INTERVAL:
        interval = max(1, int(interval_s or 3600))
        next_ts = last_due_ts + interval
        while next_ts <= now_ts:
            next_ts += interval
        return next_ts

    try:
        hour, minute = (int(part) for part in (time_of_day or "09:00").split(":"))
    except ValueError:
        hour, minute = 9, 0
    now = datetime.fromtimestamp(now_ts)
    due = _next_recurring_at(now, hour, minute, weekdays=(repeat == REPEAT_WEEKDAYS))
    return due.timestamp()
