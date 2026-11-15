"""SQLite-backed reminder persistence.

A dedicated database (``data/reminders.db`` by default) keeps scheduling state
independent of conversation memory. All sqlite work runs in a worker thread so
the event loop never blocks.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
import uuid
from pathlib import Path

from sakkath.logging_setup import get_logger
from sakkath.reminders.model import (
    Reminder,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_PENDING,
)

log = get_logger("reminders.store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id            TEXT PRIMARY KEY,
    text          TEXT NOT NULL,
    due_ts        REAL NOT NULL,
    created_ts    REAL NOT NULL,
    repeat        TEXT NOT NULL DEFAULT 'none',
    interval_s    INTEGER,
    time_of_day   TEXT,
    status        TEXT NOT NULL DEFAULT 'pending',
    fired_ts      REAL,
    last_fired_ts REAL,
    source        TEXT NOT NULL DEFAULT 'user'
);
CREATE INDEX IF NOT EXISTS idx_reminders_status_due
    ON reminders(status, due_ts);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(due_ts);
"""

_COLUMNS = (
    "id, text, due_ts, created_ts, repeat, interval_s, time_of_day, "
    "status, fired_ts, last_fired_ts, source"
)


def _row_to_reminder(row: sqlite3.Row) -> Reminder:
    return Reminder(
        id=row["id"],
        text=row["text"],
        due_ts=float(row["due_ts"]),
        created_ts=float(row["created_ts"]),
        repeat=row["repeat"] or "none",
        interval_s=int(row["interval_s"]) if row["interval_s"] is not None else None,
        time_of_day=row["time_of_day"],
        status=row["status"],
        fired_ts=float(row["fired_ts"]) if row["fired_ts"] is not None else None,
        last_fired_ts=(float(row["last_fired_ts"])
                       if row["last_fired_ts"] is not None else None),
        source=row["source"] or "user",
    )


class ReminderStore:
    def __init__(self, path: str) -> None:
        self.path = str(path)
        self._conn: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        def work() -> sqlite3.Connection:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
            conn.commit()
            return conn

        self._conn = await asyncio.to_thread(work)
        log.info("reminder store ready", extra={"path": self.path})

    async def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            await asyncio.to_thread(conn.close)

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("reminder store is not initialized")
        return self._conn

    # ------------------------------------------------------------------ write
    async def add(self, reminder: Reminder) -> Reminder:
        async with self._lock:
            conn = self._require()

            def work() -> None:
                conn.execute(
                    f"INSERT INTO reminders ({_COLUMNS}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        reminder.id, reminder.text, reminder.due_ts,
                        reminder.created_ts, reminder.repeat, reminder.interval_s,
                        reminder.time_of_day, reminder.status, reminder.fired_ts,
                        reminder.last_fired_ts, reminder.source,
                    ),
                )
                conn.commit()

            await asyncio.to_thread(work)
        return reminder

    async def record_fire(self, reminder_id: str, *, fired_ts: float,
                          next_due_ts: float | None) -> None:
        async with self._lock:
            conn = self._require()

            def work() -> None:
                if next_due_ts is None:
                    conn.execute(
                        "UPDATE reminders SET status=?, fired_ts=?, last_fired_ts=? "
                        "WHERE id=?",
                        (STATUS_DONE, fired_ts, fired_ts, reminder_id),
                    )
                else:
                    conn.execute(
                        "UPDATE reminders SET due_ts=?, last_fired_ts=? "
                        "WHERE id=?",
                        (next_due_ts, fired_ts, reminder_id),
                    )
                conn.commit()

            await asyncio.to_thread(work)

    async def cancel(self, reminder_id: str) -> bool:
        return await self._set_status(reminder_id, STATUS_CANCELLED)

    async def complete(self, reminder_id: str) -> bool:
        return await self._set_status(reminder_id, STATUS_DONE)

    async def _set_status(self, reminder_id: str, status: str) -> bool:
        async with self._lock:
            conn = self._require()

            def work() -> bool:
                cur = conn.execute(
                    "UPDATE reminders SET status=? WHERE id=? AND status=?",
                    (status, reminder_id, STATUS_PENDING),
                )
                conn.commit()
                return cur.rowcount > 0

            return await asyncio.to_thread(work)

    async def snooze(self, reminder_id: str, due_ts: float) -> bool:
        async with self._lock:
            conn = self._require()

            def work() -> bool:
                cur = conn.execute(
                    "UPDATE reminders SET due_ts=? WHERE id=? AND status=?",
                    (due_ts, reminder_id, STATUS_PENDING),
                )
                conn.commit()
                return cur.rowcount > 0

            return await asyncio.to_thread(work)

    # ------------------------------------------------------------------- read
    async def get(self, reminder_id: str) -> Reminder | None:
        async with self._lock:
            conn = self._require()

            def work() -> Reminder | None:
                row = conn.execute(
                    f"SELECT {_COLUMNS} FROM reminders WHERE id=?",
                    (reminder_id,),
                ).fetchone()
                return _row_to_reminder(row) if row else None

            return await asyncio.to_thread(work)

    async def list(self, status: str | None = STATUS_PENDING,
                   limit: int = 50) -> list[Reminder]:
        async with self._lock:
            conn = self._require()

            def work() -> list[Reminder]:
                if status is None:
                    rows = conn.execute(
                        f"SELECT {_COLUMNS} FROM reminders "
                        "ORDER BY due_ts ASC LIMIT ?",
                        (limit,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT {_COLUMNS} FROM reminders WHERE status=? "
                        "ORDER BY due_ts ASC LIMIT ?",
                        (status, limit),
                    ).fetchall()
                return [_row_to_reminder(row) for row in rows]

            return await asyncio.to_thread(work)

    async def due(self, now_ts: float) -> list[Reminder]:
        async with self._lock:
            conn = self._require()

            def work() -> list[Reminder]:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM reminders "
                    "WHERE status=? AND due_ts<=? ORDER BY due_ts ASC",
                    (STATUS_PENDING, now_ts),
                ).fetchall()
                return [_row_to_reminder(row) for row in rows]

            return await asyncio.to_thread(work)

    async def active_count(self) -> int:
        async with self._lock:
            conn = self._require()

            def work() -> int:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM reminders WHERE status=?",
                    (STATUS_PENDING,),
                ).fetchone()
                return int(row["n"]) if row else 0

            return await asyncio.to_thread(work)


def new_reminder_id() -> str:
    return uuid.uuid4().hex[:12]


def now_ts() -> float:
    return time.time()
