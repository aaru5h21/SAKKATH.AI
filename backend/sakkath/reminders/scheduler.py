"""Background scheduler that fires due reminders."""

from __future__ import annotations

import asyncio

from sakkath.logging_setup import get_logger
from sakkath.reminders.manager import ReminderManager

log = get_logger("reminders.scheduler")


class ReminderScheduler:
    def __init__(self, manager: ReminderManager, interval_s: float = 1.0) -> None:
        self.manager = manager
        self.interval_s = max(0.2, float(interval_s))
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self.running:
            return
        self._task = asyncio.create_task(self._loop(), name="reminder-scheduler")
        log.info("reminder scheduler started",
                 extra={"interval_s": self.interval_s})

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # pragma: no cover - teardown best effort
            log.warning("reminder scheduler stopped with error", exc_info=True)

    async def tick(self) -> int:
        """Fire every due reminder once; return how many fired."""
        try:
            due = await self.manager.due()
        except Exception:  # pragma: no cover - store errors must not kill loop
            log.error("could not read due reminders", exc_info=True)
            return 0
        fired = 0
        for reminder in due:
            try:
                await self.manager.fire(reminder)
                fired += 1
            except Exception:
                log.error("failed to fire reminder",
                          extra={"id": reminder.id}, exc_info=True)
        return fired

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive
                log.error("reminder scheduler tick failed", exc_info=True)
            await asyncio.sleep(self.interval_s)
