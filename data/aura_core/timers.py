from __future__ import annotations
from datetime import datetime, timedelta
import logging
import threading
import time
from typing import Callable
import uuid

from aura_core.db import Database
from aura_core.models import ActionResult

log = logging.getLogger(__name__)


def _parse_iso_ts(iso_str: str) -> float:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.timestamp()
    except Exception:
        return time.time()


class TimerService:
    """Zero-idle-CPU countdown timer service with deadline-based Condition wakeups."""

    def __init__(self, db: Database, on_expire: Callable[[str], None]):
        self.db = db
        self.on_expire = on_expire
        self._timers: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load_from_db()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="AURA-Timers", daemon=True)
        self._thread.start()
        with self._cond:
            self._cond.notify_all()

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout=1.5)

    def _load_from_db(self):
        with self._lock, self.db.connect() as conn:
            rows = conn.execute("SELECT id, label, duration_seconds, expires_at FROM timers WHERE status = 'running'").fetchall()
            now_ts = time.time()
            expired_ids = []
            for r in rows:
                exp_ts = _parse_iso_ts(r["expires_at"])
                if exp_ts > now_ts:
                    self._timers[r["id"]] = {
                        "id": r["id"],
                        "label": r["label"] or "Timer",
                        "duration": r["duration_seconds"],
                        "expires_ts": exp_ts,
                        "on_complete": None,
                    }
                else:
                    expired_ids.append((r["id"],))
            if expired_ids:
                conn.executemany("UPDATE timers SET status = 'completed' WHERE id = ?", expired_ids)

    def create(
        self,
        seconds: int,
        label: str = "Timer",
        on_complete: Callable[[], None] | None = None,
    ) -> ActionResult:
        if seconds <= 0:
            return ActionResult(False, "Timer duration must be positive.")

        now = datetime.now().astimezone()
        now_ts = time.time()
        exp_ts = now_ts + seconds
        expires_iso = (now + timedelta(seconds=seconds)).isoformat()

        with self._cond:
            existing_labels = {t["label"].lower() for t in self._timers.values()}
            final_label = label
            if final_label.lower() in existing_labels:
                if final_label.lower() == "timer":
                    idx = 2
                    while f"timer {idx}" in existing_labels:
                        idx += 1
                    final_label = f"Timer {idx}"
                elif on_complete is None:
                    for tid, t in self._timers.items():
                        if t["label"].lower() == final_label.lower():
                            t["duration"] = seconds
                            t["expires_ts"] = exp_ts
                            with self.db.connect() as conn:
                                conn.execute(
                                    "UPDATE timers SET duration_seconds=?, remaining_seconds=?, expires_at=? WHERE id=?",
                                    (seconds, seconds, expires_iso, tid),
                                )
                            self._cond.notify_all()
                            mins, secs = divmod(seconds, 60)
                            time_str = f"{mins}m {secs}s" if mins else f"{secs} seconds"
                            return ActionResult(True, f"Reset '{final_label}' timer to {time_str}.", {"timer_id": tid})
                else:
                    idx = 2
                    base = final_label
                    while f"{base} ({idx})".lower() in existing_labels:
                        idx += 1
                    final_label = f"{base} ({idx})"

            timer_id = str(uuid.uuid4())[:8]
            self._timers[timer_id] = {
                "id": timer_id,
                "label": final_label,
                "duration": seconds,
                "expires_ts": exp_ts,
                "on_complete": on_complete,
            }
            self._cond.notify_all()

        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO timers (id, label, duration_seconds, remaining_seconds, started_at, expires_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'running')
                """,
                (timer_id, final_label, seconds, seconds, now.isoformat(), expires_iso),
            )

        mins, secs = divmod(seconds, 60)
        time_str = f"{mins}m {secs}s" if mins else f"{secs} seconds"
        return ActionResult(
            True,
            f"Timer set for {time_str} ({final_label}).",
            {"timer_id": timer_id, "duration": seconds, "label": final_label},
        )

    def cancel(self, timer_id: str | None = None) -> ActionResult:
        with self._cond:
            if not self._timers:
                return ActionResult(False, "No active timers running.")

            target_id = timer_id or next(iter(self._timers))
            if target_id not in self._timers:
                return ActionResult(False, f"Timer {target_id} not found.")

            label = self._timers[target_id].get("label", "Timer")
            del self._timers[target_id]
            self._cond.notify_all()

        with self.db.connect() as conn:
            conn.execute("UPDATE timers SET status = 'cancelled' WHERE id = ?", (target_id,))

        return ActionResult(True, f"Timer '{label}' cancelled.")

    def cancel_all(self) -> ActionResult:
        with self._cond:
            count = len(self._timers)
            self._timers.clear()
            self._cond.notify_all()

        with self.db.connect() as conn:
            conn.execute("UPDATE timers SET status = 'cancelled' WHERE status = 'running'")

        return ActionResult(True, f"Cleared {count} running timer(s).")

    def list_active(self) -> list[dict]:
        with self._lock:
            if not self._timers:
                return []
            now_ts = time.time()
            active = []
            for t in self._timers.values():
                rem = max(0, int(t["expires_ts"] - now_ts))
                dur = t["duration"]
                active.append({
                    "id": t["id"],
                    "label": t["label"],
                    "duration": dur,
                    "remaining": rem,
                    "progress": round(1 - (rem / dur), 3) if dur else 1,
                })
            return active

    def _worker(self):
        while not self._stop.is_set():
            expired: list[tuple[str, str, Callable[[], None] | None]] = []
            with self._cond:
                if not self._timers:
                    self._cond.wait()
                    continue

                now_ts = time.time()
                next_exp = None
                for tid, t in list(self._timers.items()):
                    if now_ts >= t["expires_ts"]:
                        expired.append((tid, t["label"], t.get("on_complete")))
                        del self._timers[tid]
                    elif next_exp is None or t["expires_ts"] < next_exp:
                        next_exp = t["expires_ts"]

                if not expired and next_exp is not None:
                    wait_secs = max(0.05, min(next_exp - now_ts, 3600.0))
                    self._cond.wait(timeout=wait_secs)
                    continue

            if expired:
                with self.db.connect() as conn:
                    conn.executemany("UPDATE timers SET status = 'completed' WHERE id = ?", [(tid,) for tid, _, _ in expired])
                for tid, label, cb in expired:
                    log.info("Timer expired: %s (%s)", tid, label)
                    if cb is not None:
                        threading.Thread(target=cb, name=f"AURA-Delayed-{tid}", daemon=True).start()
                    else:
                        try:
                            self.on_expire(f"Timer complete: {label} has finished!")
                        except Exception:
                            log.exception("Timer notification failed")


class PomodoroService:
    """Zero-idle-CPU Pomodoro cycle manager with deadline-based Condition wakeups."""

    def __init__(self, db: Database, on_phase_change: Callable[[str], None]):
        self.db = db
        self.on_phase_change = on_phase_change
        self.active_session: dict | None = None
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load_from_db()

    def _load_from_db(self):
        with self._lock, self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, work_minutes, break_minutes, total_cycles, current_cycle, phase, ends_at FROM pomodoros WHERE status = 'running' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return
            ends_ts = _parse_iso_ts(row["ends_at"])
            if ends_ts > time.time():
                phase = row["phase"] or "work"
                mins = int(row["work_minutes"]) if phase == "work" else int(row["break_minutes"])
                self.active_session = {
                    "work_minutes": int(row["work_minutes"]),
                    "break_minutes": int(row["break_minutes"]),
                    "total_cycles": int(row["total_cycles"]),
                    "current_cycle": int(row["current_cycle"]),
                    "phase": phase,
                    "phase_duration": max(60, mins * 60),
                    "ends_ts": ends_ts,
                    "status": "running",
                }
            else:
                conn.execute("UPDATE pomodoros SET status = 'completed' WHERE status = 'running'")

    def start_worker(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="AURA-Pomodoro", daemon=True)
        self._thread.start()
        with self._cond:
            self._cond.notify_all()

    def stop_worker(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout=1.5)

    def start(self, work_minutes: int = 50, break_minutes: int = 10, cycles: int = 4) -> ActionResult:
        if work_minutes < 1 or work_minutes > 360:
            return ActionResult(False, "Pomodoro duration must be between 1 and 360 minutes.")
        if break_minutes < 0 or break_minutes > 120:
            return ActionResult(False, "Break duration must be between 0 and 120 minutes.")
        if cycles < 1 or cycles > 24:
            return ActionResult(False, "Pomodoro cycles must be between 1 and 24.")

        now = datetime.now().astimezone()
        phase_seconds = work_minutes * 60
        ends_ts = time.time() + phase_seconds
        ends_iso = (now + timedelta(seconds=phase_seconds)).isoformat()

        with self._cond:
            self.active_session = {
                "work_minutes": work_minutes,
                "break_minutes": break_minutes,
                "total_cycles": cycles,
                "current_cycle": 1,
                "phase": "work",
                "phase_duration": phase_seconds,
                "ends_ts": ends_ts,
                "status": "running",
            }
            self._cond.notify_all()

        with self.db.connect() as conn:
            conn.execute("UPDATE pomodoros SET status = 'cancelled' WHERE status = 'running'")
            conn.execute(
                """
                INSERT INTO pomodoros (work_minutes, break_minutes, total_cycles, current_cycle, phase, started_at, ends_at, status)
                VALUES (?, ?, ?, 1, 'work', ?, ?, 'running')
                """,
                (work_minutes, break_minutes, cycles, now.isoformat(), ends_iso),
            )

        return ActionResult(
            True,
            f"Pomodoro started! Cycle 1 of {cycles}: {work_minutes} minutes of deep focus.",
            {"phase": "work", "minutes": work_minutes, "cycle": 1, "total_cycles": cycles},
        )

    def cancel(self) -> ActionResult:
        with self._cond:
            if not self.active_session or self.active_session["status"] != "running":
                return ActionResult(False, "No active Pomodoro session.")
            self.active_session = None
            self._cond.notify_all()

        with self.db.connect() as conn:
            conn.execute("UPDATE pomodoros SET status = 'cancelled' WHERE status = 'running'")

        return ActionResult(True, "Pomodoro session stopped.")

    def get_status(self) -> dict | None:
        with self._lock:
            s = self.active_session
            if not s or s["status"] != "running":
                return None
            rem = max(0, int(s["ends_ts"] - time.time()))
            dur = s["phase_duration"]
            return {
                "status": "running",
                "phase": s["phase"],
                "current_cycle": s["current_cycle"],
                "total_cycles": s["total_cycles"],
                "remaining_seconds": rem,
                "total_seconds": dur,
                "progress": round(1 - (rem / dur), 3) if dur else 1,
            }

    def _worker(self):
        while not self._stop.is_set():
            transition_msg = None
            completed_all = False
            db_phase_update: tuple[str, int, str] | None = None

            with self._cond:
                s = self.active_session
                if not s or s["status"] != "running":
                    self._cond.wait()
                    continue

                now_ts = time.time()
                if now_ts < s["ends_ts"]:
                    wait_secs = max(0.05, min(s["ends_ts"] - now_ts, 3600.0))
                    self._cond.wait(timeout=wait_secs)
                    continue

                if s["phase"] == "work" and s["break_minutes"] > 0:
                    s["phase"] = "break"
                    s["phase_duration"] = s["break_minutes"] * 60
                    s["ends_ts"] = now_ts + s["phase_duration"]
                    ends_iso = datetime.fromtimestamp(s["ends_ts"]).astimezone().isoformat()
                    db_phase_update = ("break", s["current_cycle"], ends_iso)
                    transition_msg = f"Work cycle {s['current_cycle']} complete! Time for a {s['break_minutes']}-minute break."
                elif s["current_cycle"] < s["total_cycles"]:
                    s["current_cycle"] += 1
                    s["phase"] = "work"
                    s["phase_duration"] = s["work_minutes"] * 60
                    s["ends_ts"] = now_ts + s["phase_duration"]
                    ends_iso = datetime.fromtimestamp(s["ends_ts"]).astimezone().isoformat()
                    db_phase_update = ("work", s["current_cycle"], ends_iso)
                    transition_msg = f"Break over! Starting focus cycle {s['current_cycle']} of {s['total_cycles']} ({s['work_minutes']}m)."
                else:
                    completed_all = True
                    self.active_session = None
                    transition_msg = "Congratulations! All Pomodoro cycles completed. Great session!"

            if completed_all:
                with self.db.connect() as conn:
                    conn.execute("UPDATE pomodoros SET status = 'completed' WHERE status = 'running'")
            elif db_phase_update:
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE pomodoros SET phase = ?, current_cycle = ?, ends_at = ? WHERE status = 'running'",
                        db_phase_update,
                    )

            if transition_msg:
                log.info("Pomodoro transition: %s", transition_msg)
                try:
                    self.on_phase_change(transition_msg)
                except Exception:
                    log.exception("Pomodoro notification failed")
