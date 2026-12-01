from __future__ import annotations
from datetime import datetime, timedelta
import logging
import threading
import time
from typing import Callable

from aura_core.db import Database
from aura_core.models import ActionResult
from aura_core.timers import _parse_iso_ts

log = logging.getLogger(__name__)


class ReminderService:
    """Zero-idle-CPU persistent SQLite-backed reminder manager."""

    def __init__(self, db: Database, on_notify: Callable[[str], None]):
        self.db = db
        self.on_notify = on_notify
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._has_pending = False
        self._gen = 0
        self._thread: threading.Thread | None = None
        self._refresh_pending_flag()

    def _refresh_pending_flag(self):
        with self.db.connect() as conn:
            row = conn.execute("SELECT 1 FROM reminders WHERE status = 'pending' LIMIT 1").fetchone()
        with self._cond:
            self._has_pending = row is not None
            self._gen += 1
            self._cond.notify_all()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="AURA-Reminders", daemon=True)
        self._thread.start()
        with self._cond:
            self._cond.notify_all()

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout=1.5)

    def create(self, text: str, datetime_value: str, recurrence: str | None = None) -> ActionResult:
        scheduled = datetime.fromisoformat(datetime_value).astimezone()
        now = datetime.now().astimezone()
        if scheduled <= now:
            return ActionResult(False, "Reminder time must be in the future.")

        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO reminders (text, created_at, scheduled_at, recurrence, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (text.strip(), now.isoformat(timespec="seconds"), scheduled.isoformat(timespec="seconds"), recurrence),
            )
            reminder_id = cursor.lastrowid

        with self._cond:
            self._has_pending = True
            self._gen += 1
            self._cond.notify_all()

        friendly_time = scheduled.strftime("%b %d at %I:%M %p")
        return ActionResult(
            True,
            f"Reminder #{reminder_id} set for {friendly_time}: '{text}'",
            {"reminder_id": reminder_id, "scheduled_at": scheduled.isoformat()},
        )

    def list_all(self, status: str = "pending") -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = ? ORDER BY scheduled_at ASC",
                (status,),
            ).fetchall()
            return [dict(row) for row in rows]

    def delete(self, reminder_id: int) -> ActionResult:
        with self.db.connect() as conn:
            cursor = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            if cursor.rowcount == 0:
                return ActionResult(False, f"Reminder #{reminder_id} not found.")
        self._refresh_pending_flag()
        return ActionResult(True, f"Reminder #{reminder_id} deleted.")

    def snooze(self, reminder_id: int, minutes: int = 10) -> ActionResult:
        new_time = (datetime.now().astimezone() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
        with self.db.connect() as conn:
            cursor = conn.execute(
                "UPDATE reminders SET scheduled_at = ?, status = 'pending' WHERE id = ?",
                (new_time, reminder_id),
            )
            if cursor.rowcount == 0:
                return ActionResult(False, f"Reminder #{reminder_id} not found.")
        with self._cond:
            self._has_pending = True
            self._gen += 1
            self._cond.notify_all()
        return ActionResult(True, f"Reminder #{reminder_id} snoozed for {minutes} minutes.")

    def _worker(self):
        while not self._stop.is_set():
            with self._cond:
                if not self._has_pending:
                    self._cond.wait()
                    continue
                start_gen = self._gen

            next_wait: float | None = None
            try:
                now_ts = time.time()
                now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
                with self.db.connect() as conn:
                    rows = conn.execute(
                        "SELECT id, text, recurrence, scheduled_at FROM reminders WHERE status = 'pending'"
                    ).fetchall()

                    for row in rows:
                        sched_ts = _parse_iso_ts(row["scheduled_at"])
                        if sched_ts > now_ts:
                            diff = sched_ts - now_ts
                            if next_wait is None or diff < next_wait:
                                next_wait = diff
                            continue

                        reminder_id = row["id"]
                        text = row["text"]
                        recurrence = row["recurrence"]

                        log.info("Reminder triggered: %s", text)
                        try:
                            self.on_notify(f"Reminder: {text}")
                        except Exception:
                            log.exception("Notification failed")

                        if recurrence == "daily":
                            next_time = (datetime.fromisoformat(row["scheduled_at"]).astimezone() + timedelta(days=1)).isoformat(timespec="seconds")
                            conn.execute(
                                "UPDATE reminders SET scheduled_at = ?, last_triggered_at = ? WHERE id = ?",
                                (next_time, now_iso, reminder_id),
                            )
                            diff = _parse_iso_ts(next_time) - now_ts
                            if diff > 0 and (next_wait is None or diff < next_wait):
                                next_wait = diff
                        elif recurrence == "weekly":
                            next_time = (datetime.fromisoformat(row["scheduled_at"]).astimezone() + timedelta(weeks=1)).isoformat(timespec="seconds")
                            conn.execute(
                                "UPDATE reminders SET scheduled_at = ?, last_triggered_at = ? WHERE id = ?",
                                (next_time, now_iso, reminder_id),
                            )
                            diff = _parse_iso_ts(next_time) - now_ts
                            if diff > 0 and (next_wait is None or diff < next_wait):
                                next_wait = diff
                        else:
                            conn.execute(
                                "UPDATE reminders SET status = 'completed', last_triggered_at = ? WHERE id = ?",
                                (now_iso, reminder_id),
                            )
            except Exception:
                log.exception("Reminder worker check failed")
                next_wait = 10.0

            with self._cond:
                if self._stop.is_set():
                    break
                if self._gen != start_gen:
                    self._has_pending = True
                    continue
                self._has_pending = next_wait is not None
                if self._has_pending and next_wait is not None:
                    self._cond.wait(timeout=max(0.2, min(next_wait, 3600.0)))
