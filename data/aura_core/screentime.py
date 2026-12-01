from __future__ import annotations
import ctypes
from datetime import datetime
import logging
import re
import subprocess
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

_SAMPLE_INTERVAL = 5.0
_IDLE_POLL_INTERVAL = 15.0
_IDLE_THRESHOLD_SECS = 120.0
_FLUSH_INTERVAL_SECS = 60.0
_QUOTED_NAME_RE = re.compile(r'"([^"]+)"')
_LOCK_APPS = frozenset(("loginwindow", "ScreenSaverEngine"))


def format_duration(seconds: int, include_seconds: bool = False) -> str:
    """Formats seconds into a crisp human-readable duration."""
    secs = max(0, int(seconds))
    hrs, rem = divmod(secs, 3600)
    mins, s = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins:02d}m" if not include_seconds else f"{hrs}h {mins:02d}m {s:02d}s"
    if mins > 0:
        return f"{mins}m {s:02d}s" if include_seconds else f"{mins}m"
    return f"{s}s"


class ScreenTimeService:
    """Low-overhead macOS active screen-time, per-app usage, and hourly activity tracker."""

    def __init__(self, db):
        self.db = db
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._cg = None
        self._cg_failed = False
        self._asn_cache: dict[str, str] = {}

        self._day: str = datetime.now().strftime("%Y-%m-%d")
        self._active_secs: int = 0
        self._idle_secs: int = 0
        self._switches: int = 0
        self._longest_streak_secs: int = 0
        self._current_streak_secs: int = 0
        self._current_app: str = "Desktop"
        self._has_seen_app: bool = False
        self._is_idle: bool = False
        self._apps: dict[str, int] = {}
        self._hours: list[int] = [0] * 24

        self._dirty_daily: bool = False
        self._dirty_apps: set[str] = set()
        self._dirty_hours: set[int] = set()
        self._last_flush_ts: float = time.monotonic()
        self._last_sample_mono: float = time.monotonic()
        self._cached_summary: dict[str, Any] | None = None
        self._summary_dirty: bool = True

        self._load_day(self._day)

    def _load_cg(self):
        if self._cg is not None or self._cg_failed:
            return self._cg
        try:
            cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
            cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
            cg.CGMainDisplayID.restype = ctypes.c_uint32
            cg.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
            cg.CGDisplayIsAsleep.restype = ctypes.c_int
            self._cg = cg
        except Exception as exc:
            self._cg_failed = True
            log.debug("CoreGraphics idle inspection unavailable: %s", exc)
        return self._cg

    def _get_idle_and_sleep(self) -> tuple[float, bool]:
        cg = self._load_cg()
        if cg is None:
            return 0.0, False
        try:
            asleep = bool(cg.CGDisplayIsAsleep(cg.CGMainDisplayID()))
            idle_secs = float(cg.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF))
            return max(0.0, idle_secs), asleep
        except Exception:
            return 0.0, False

    def _get_frontmost_app(self) -> str | None:
        try:
            asn = subprocess.check_output(["lsappinfo", "front"], text=True, timeout=1.0).strip()
            if not asn:
                return None
            cached = self._asn_cache.get(asn)
            if cached:
                return cached
            out = subprocess.check_output(["lsappinfo", "info", "-only", "name", asn], text=True, timeout=1.0)
            m = _QUOTED_NAME_RE.search(out)
            if m:
                app_name = m.group(1).strip()
                if len(self._asn_cache) >= 64:
                    self._asn_cache.clear()
                self._asn_cache[asn] = app_name
                return app_name
        except Exception:
            pass
        return None

    def _load_day(self, day_str: str):
        try:
            with self.db.connect() as conn:
                row = conn.execute(
                    "SELECT active_seconds, idle_seconds, switches, longest_streak_seconds FROM screen_time_daily WHERE day = ?",
                    (day_str,),
                ).fetchone()
                if row:
                    self._active_secs = int(row["active_seconds"])
                    self._idle_secs = int(row["idle_seconds"])
                    self._switches = int(row["switches"])
                    self._longest_streak_secs = int(row["longest_streak_seconds"])
                app_rows = conn.execute(
                    "SELECT app_name, seconds FROM screen_time_apps WHERE day = ?",
                    (day_str,),
                ).fetchall()
                for r in app_rows:
                    self._apps[str(r["app_name"])] = int(r["seconds"])
                hour_rows = conn.execute(
                    "SELECT hour, seconds FROM screen_time_hours WHERE day = ?",
                    (day_str,),
                ).fetchall()
                for r in hour_rows:
                    h = int(r["hour"])
                    if 0 <= h < 24:
                        self._hours[h] = int(r["seconds"])
        except Exception as exc:
            log.debug("Failed loading screen time state: %s", exc)

    def _flush_locked(self):
        if not (self._dirty_daily or self._dirty_apps or self._dirty_hours):
            return
        day = self._day
        active_secs = self._active_secs
        idle_secs = self._idle_secs
        switches = self._switches
        longest = self._longest_streak_secs
        apps_snapshot = [(day, app, self._apps[app]) for app in self._dirty_apps]
        hours_snapshot = [(day, h, self._hours[h]) for h in self._dirty_hours]
        dirty_daily = self._dirty_daily

        self._dirty_daily = False
        self._dirty_apps.clear()
        self._dirty_hours.clear()
        self._last_flush_ts = time.monotonic()

        try:
            with self.db.connect() as conn:
                if dirty_daily:
                    conn.execute(
                        """
                        INSERT INTO screen_time_daily (day, active_seconds, idle_seconds, switches, longest_streak_seconds)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(day) DO UPDATE SET
                            active_seconds = excluded.active_seconds,
                            idle_seconds = excluded.idle_seconds,
                            switches = excluded.switches,
                            longest_streak_seconds = excluded.longest_streak_seconds
                        """,
                        (day, active_secs, idle_secs, switches, longest),
                    )
                if apps_snapshot:
                    conn.executemany(
                        """
                        INSERT INTO screen_time_apps (day, app_name, seconds)
                        VALUES (?, ?, ?)
                        ON CONFLICT(day, app_name) DO UPDATE SET seconds = excluded.seconds
                        """,
                        apps_snapshot,
                    )
                if hours_snapshot:
                    conn.executemany(
                        """
                        INSERT INTO screen_time_hours (day, hour, seconds)
                        VALUES (?, ?, ?)
                        ON CONFLICT(day, hour) DO UPDATE SET seconds = excluded.seconds
                        """,
                        hours_snapshot,
                    )
        except Exception as exc:
            log.debug("Failed flushing screen time metrics: %s", exc)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._last_sample_mono = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="AURA-ScreenTime", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        with self._lock:
            self._flush_locked()

    def _sample_once(self) -> bool:
        now_dt = datetime.now()
        today_str = now_dt.strftime("%Y-%m-%d")
        now_mono = time.monotonic()

        idle_secs, display_asleep = self._get_idle_and_sleep()
        is_idle = display_asleep or idle_secs >= _IDLE_THRESHOLD_SECS
        front_app = None if is_idle else self._get_frontmost_app()
        if front_app in _LOCK_APPS:
            is_idle = True
            front_app = None

        with self._lock:
            # Handle midnight date boundary cleanly
            if today_str != self._day:
                self._flush_locked()
                self._day = today_str
                self._active_secs = 0
                self._idle_secs = 0
                self._switches = 0
                self._longest_streak_secs = 0
                self._current_streak_secs = 0
                self._apps.clear()
                self._hours = [0] * 24

            max_step = (_IDLE_POLL_INTERVAL if self._is_idle else _SAMPLE_INTERVAL) + 2.0
            raw_delta = max(0.0, now_mono - self._last_sample_mono)
            self._last_sample_mono = now_mono
            if display_asleep and raw_delta > max_step:
                dt = 0
            else:
                dt = int(round(min(raw_delta, max_step)))
                if dt <= 0:
                    dt = 1

            self._is_idle = is_idle
            if is_idle:
                if dt > 0:
                    self._idle_secs += dt
                    self._dirty_daily = True
                self._current_streak_secs = 0
            else:
                app_name = front_app or self._current_app or "Desktop"
                if self._has_seen_app and app_name != self._current_app:
                    self._switches += 1
                self._current_app = app_name
                self._has_seen_app = True

                self._active_secs += dt
                self._current_streak_secs += dt
                if self._current_streak_secs > self._longest_streak_secs:
                    self._longest_streak_secs = self._current_streak_secs

                self._apps[app_name] = self._apps.get(app_name, 0) + dt
                h = now_dt.hour
                self._hours[h] += dt

                self._dirty_daily = True
                self._dirty_apps.add(app_name)
                self._dirty_hours.add(h)

            self._summary_dirty = True
            if (now_mono - self._last_flush_ts) >= _FLUSH_INTERVAL_SECS:
                self._flush_locked()
            return is_idle

    def _run(self):
        is_idle = self._sample_once()
        while not self._stop_event.wait(_IDLE_POLL_INTERVAL if is_idle else _SAMPLE_INTERVAL):
            try:
                is_idle = self._sample_once()
            except Exception:
                log.debug("Screen time sample error", exc_info=True)

    def get_summary(self) -> dict[str, Any]:
        """Returns cached in-memory screen-time snapshot for low-CPU UI polling & voice queries."""
        cur_hour = datetime.now().hour
        with self._lock:
            if not self._summary_dirty and self._cached_summary is not None and self._cached_summary.get("current_hour") == cur_hour:
                return self._cached_summary
            active_secs = self._active_secs
            idle_secs = self._idle_secs
            switches = self._switches
            longest_streak = self._longest_streak_secs
            current_streak = self._current_streak_secs
            current_app = self._current_app
            status = "idle" if self._is_idle else "active"
            hours = list(self._hours)
            all_pairs = sorted(self._apps.items(), key=lambda kv: kv[1], reverse=True)
            day = self._day

            denom = max(1, active_secs)
            all_apps = [
                {
                    "name": name,
                    "seconds": sec,
                    "pct": max(1, round((sec * 100) / denom)) if sec > 0 else 0,
                }
                for name, sec in all_pairs
            ]
            top_apps = all_apps[:4]

            peak_hour = None
            peak_secs = 0
            for idx, h_sec in enumerate(hours):
                if h_sec > peak_secs:
                    peak_secs = h_sec
                    peak_hour = idx

            summary = {
                "day": day,
                "active_seconds": active_secs,
                "idle_seconds": idle_secs,
                "switches": switches,
                "longest_streak_seconds": longest_streak,
                "current_streak_seconds": current_streak,
                "current_app": current_app,
                "status": status,
                "peak_hour": peak_hour,
                "peak_hour_seconds": peak_secs,
                "hourly": hours,
                "top_apps": top_apps,
                "all_apps": all_apps,
                "current_hour": cur_hour,
            }
            self._cached_summary = summary
            self._summary_dirty = False
            return summary

    def format_voice_report(self) -> str:
        s = self.get_summary()
        active_str = format_duration(s["active_seconds"], include_seconds=True)
        if s["active_seconds"] <= 0:
            return "Screen time tracking is active now — check back in a moment as activity builds up."
        top = s["top_apps"][:3]
        top_desc = ", ".join(f"{a['name']} ({format_duration(a['seconds'])}, {a['pct']}%)" for a in top)
        streak_str = format_duration(s["longest_streak_seconds"])
        parts = [f"Today's active screen time is {active_str} across {s['switches']} app switches (longest continuous streak: {streak_str})."]
        if top_desc:
            parts.append(f"Top apps: {top_desc}.")
        return " ".join(parts)
