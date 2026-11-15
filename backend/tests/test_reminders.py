"""Reminder parsing, persistence, scheduling and tools."""

from __future__ import annotations

import time
from datetime import date, datetime, time as dt_time, timedelta

import pytest

from sakkath.reminders import ReminderManager, ReminderScheduler, ReminderStore
from sakkath.reminders.model import (
    REPEAT_DAILY,
    REPEAT_INTERVAL,
    REPEAT_NONE,
    REPEAT_WEEKDAYS,
    STATUS_DONE,
    STATUS_PENDING,
)
from sakkath.reminders.parser import next_due_after, parse_when
from sakkath.reminders.tools import register_reminder_tools
from sakkath.tools.executor import ACTOR_USER, ToolExecutor
from sakkath.tools.registry import ToolRegistry

TODAY = date.today()
NOW = datetime.combine(TODAY, dt_time(10, 0))


def test_parse_relative_durations():
    assert parse_when("in 10 minutes", now=NOW).due_ts == (NOW + timedelta(minutes=10)).timestamp()
    assert parse_when("in 2 hours", now=NOW).due_ts == (NOW + timedelta(hours=2)).timestamp()
    assert parse_when("in 30 seconds", now=NOW).due_ts == (NOW + timedelta(seconds=30)).timestamp()
    assert parse_when("in half an hour", now=NOW).due_ts == (NOW + timedelta(minutes=30)).timestamp()
    parsed = parse_when("in a day", now=NOW)
    assert parsed.repeat == REPEAT_NONE
    assert parsed.due_ts == (NOW + timedelta(days=1)).timestamp()


def _next_weekday_at(now: datetime, hour: int, minute: int) -> datetime:
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


def test_parse_absolute_and_recurring():
    tomorrow = parse_when("tomorrow at 09:30", now=NOW)
    assert tomorrow.due_ts == datetime.combine(
        TODAY + timedelta(days=1), dt_time(9, 30)).timestamp()

    daily = parse_when("daily at 08:00", now=NOW)
    assert daily.repeat == REPEAT_DAILY
    assert daily.time_of_day == "08:00"
    # 08:00 has already passed at 10:00, so it schedules for tomorrow.
    assert datetime.fromtimestamp(daily.due_ts) == datetime.combine(
        TODAY + timedelta(days=1), dt_time(8, 0))

    weekdays = parse_when("weekdays at 9am", now=NOW)
    assert weekdays.repeat == REPEAT_WEEKDAYS
    assert weekdays.time_of_day == "09:00"
    assert datetime.fromtimestamp(weekdays.due_ts) == _next_weekday_at(NOW, 9, 0)

    interval = parse_when("every 45 minutes", now=NOW)
    assert interval.repeat == REPEAT_INTERVAL
    assert interval.interval_s == 45 * 60
    assert interval.due_ts == (NOW + timedelta(minutes=45)).timestamp()


def test_parse_iso_and_time_only():
    assert parse_when("2026-11-15T09:00:00", now=NOW).due_ts == \
        datetime(2026, 11, 15, 9, 0).timestamp()
    assert parse_when("19:30", now=NOW).due_ts == datetime.combine(
        TODAY, dt_time(19, 30)).timestamp()
    # A time already past today rolls to tomorrow.
    assert parse_when("08:00", now=NOW).due_ts == datetime.combine(
        TODAY + timedelta(days=1), dt_time(8, 0)).timestamp()
    with pytest.raises(ValueError):
        parse_when("today at 08:00", now=NOW)
    with pytest.raises(ValueError):
        parse_when("sometime soon", now=NOW)


def test_next_due_after_interval_and_daily():
    now_ts = NOW.timestamp()
    nxt = next_due_after(
        repeat=REPEAT_INTERVAL, interval_s=60, time_of_day=None,
        last_due_ts=now_ts - 300, now_ts=now_ts)
    assert nxt == pytest.approx(now_ts + 60)

    daily = next_due_after(
        repeat=REPEAT_DAILY, interval_s=None, time_of_day="08:00",
        last_due_ts=now_ts, now_ts=now_ts)
    assert datetime.fromtimestamp(daily) == datetime.combine(
        TODAY + timedelta(days=1), dt_time(8, 0))

    assert next_due_after(
        repeat=REPEAT_NONE, interval_s=None, time_of_day=None,
        last_due_ts=now_ts, now_ts=now_ts) is None


@pytest.fixture
async def manager(tmp_path, bus, settings):
    settings.reminders.path = str(tmp_path / "reminders.db")
    store = ReminderStore(settings.reminders.path)
    instance = ReminderManager(store, bus, settings.reminders)
    await instance.startup()
    yield instance
    await instance.shutdown()


async def test_manager_create_list_cancel_publishes_events(manager, bus):
    events: list[str] = []
    bus.subscribe("reminder.*", lambda event: events.append(event.topic))

    reminder = await manager.create("drink water", when="in 10 minutes")
    assert reminder.status == STATUS_PENDING
    listed = await manager.list()
    assert [item.id for item in listed] == [reminder.id]

    assert await manager.cancel(reminder.id) is True
    assert await manager.list() == []
    assert await manager.cancel(reminder.id) is False
    assert "reminder.created" in events
    assert "reminder.cancelled" in events


async def test_manager_snooze_and_complete(manager):
    reminder = await manager.create("stand up", when="in 5 minutes")
    snoozed = await manager.snooze(reminder.id, 10)
    assert snoozed is not None
    assert snoozed.due_ts > reminder.due_ts

    assert await manager.complete(reminder.id) is True
    done = await manager.list("done")
    assert done and done[0].status == STATUS_DONE
    assert await manager.snooze(reminder.id, 5) is None


async def test_scheduler_fires_due_reminder_and_reschedules(manager):
    reminder = await manager.create(
        "tick", due_ts=time.time() - 0.5, repeat="interval", interval_s=1)
    scheduler = ReminderScheduler(manager, 0.05)

    fired = await scheduler.tick()
    assert fired == 1
    current = await manager.get(reminder.id)
    assert current is not None
    assert current.due_ts > reminder.due_ts
    assert current.status == STATUS_PENDING


async def test_reminder_tools_roundtrip(manager, settings, bus):
    registry = ToolRegistry()
    register_reminder_tools(registry, manager)
    executor = ToolExecutor(registry, bus, settings)
    settings.security.auto_confirm_below_risk = 45

    created = await executor.execute(
        "set_reminder", {"text": "call mom", "when": "in 20 minutes"},
        initiated_by=ACTOR_USER)
    assert created.ok, created.error
    reminder_id = created.data["reminder"]["id"]

    listed = await executor.execute("list_reminders", {}, initiated_by=ACTOR_USER)
    assert listed.ok
    assert [item["id"] for item in listed.data["reminders"]] == [reminder_id]

    snoozed = await executor.execute(
        "snooze_reminder", {"id": reminder_id, "minutes": 5}, initiated_by=ACTOR_USER)
    assert snoozed.ok

    cancelled = await executor.execute(
        "cancel_reminder", {"id": reminder_id}, initiated_by=ACTOR_USER)
    assert cancelled.ok
    executor.close()


async def test_upcoming_text_mentions_reminder(manager):
    await manager.create("stretch", when="in 2 hours")
    text = await manager.upcoming_text()
    assert "stretch" in text
    assert "due=" in text
