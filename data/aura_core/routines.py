from __future__ import annotations
import logging
import threading
from aura_core.models import ActionResult

log = logging.getLogger(__name__)

_ROUTINE_NAMES = {
    "study_mode": "Study Mode",
    "coding_mode": "Coding Mode",
}


class RoutineManager:
    """Orchestrates Study and Coding routines with seamless mode switching."""

    def __init__(self, handlers, pomodoro_service, timer_service):
        self.handlers = handlers
        self.pomodoros = pomodoro_service
        self.timers = timer_service
        self._lock = threading.Lock()
        self.current_routine: str | None = None

    @staticmethod
    def _dispatch_bg(*calls) -> None:
        """Runs blocking macOS side-effects concurrently off the request thread."""
        def _runner():
            for fn, args in calls:
                try:
                    fn(*args)
                except Exception as exc:
                    log.debug("Background routine step failed (%s): %s", getattr(fn, "__name__", fn), exc)

        threading.Thread(target=_runner, daemon=True).start()

    def get_active_mode(self) -> str | None:
        """Returns the human-readable name of any active mode/focus session, or None."""
        with self._lock:
            pomo_status = self.pomodoros.get_status()
            if pomo_status and pomo_status.get("phase") in ("work", "break"):
                return _ROUTINE_NAMES.get(self.current_routine, "Focus Session")
            return _ROUTINE_NAMES.get(self.current_routine) if self.current_routine else None

    def stop_all_active_modes(self) -> str | None:
        """Stops any running mode or Pomodoro session and returns its name, or None."""
        with self._lock:
            pomo_status = self.pomodoros.get_status()
            if pomo_status and pomo_status.get("phase") in ("work", "break"):
                active_name = _ROUTINE_NAMES.get(self.current_routine, "Focus Session")
            else:
                active_name = _ROUTINE_NAMES.get(self.current_routine) if self.current_routine else None
            if pomo_status:
                self.pomodoros.cancel()
            self.current_routine = None
            return active_name

    def study_mode(self) -> ActionResult:
        """Deep Study Mode: opens Chrome, Documents, sets volume 30%, starts 50m Pomodoro."""
        with self._lock:
            prev_mode = _ROUTINE_NAMES.get(self.current_routine, "Focus Session") if self.pomodoros.get_status() else None
            if prev_mode:
                self.pomodoros.cancel()
            self.current_routine = "study_mode"
            log.info("Activating Study Mode (previous mode: %s)", prev_mode)
            self.pomodoros.start(work_minutes=50, break_minutes=10, cycles=4)
        self._dispatch_bg(
            (self.handlers.open_app, ("chrome",)),
            (self.handlers.open_known_folder, ("documents",)),
            (self.handlers.set_volume, (30,)),
        )

        prefix = f"The previous mode ({prev_mode}) has been stopped. Now running Study Mode as requested! " if prev_mode else "Study Mode activated! "
        return ActionResult(
            True,
            f"{prefix}Research browser and documents are open, volume calibrated to 30%, and a 50-minute Pomodoro focus session has started.",
            {"routine": "study_mode", "pomodoro_minutes": 50, "volume": 30, "previous_mode": prev_mode},
        )

    def coding_mode(self) -> ActionResult:
        """Developer Coding Mode: opens Terminal, GitHub, sets volume 20%, starts 45m sprint."""
        with self._lock:
            prev_mode = _ROUTINE_NAMES.get(self.current_routine, "Focus Session") if self.pomodoros.get_status() else None
            if prev_mode:
                self.pomodoros.cancel()
            self.current_routine = "coding_mode"
            log.info("Activating Coding Mode (previous mode: %s)", prev_mode)
            self.pomodoros.start(work_minutes=45, break_minutes=10, cycles=3)
        self._dispatch_bg(
            (self.handlers.open_app, ("terminal",)),
            (self.handlers.open_shortcut, ("github",)),
            (self.handlers.set_volume, (20,)),
        )

        prefix = f"The previous mode ({prev_mode}) has been stopped. Now running Coding Mode as requested! " if prev_mode else "Coding Mode engaged! "
        return ActionResult(
            True,
            f"{prefix}Terminal launched, GitHub repository opened, volume set to 20%, and a 45-minute focus session started. Happy hacking!",
            {"routine": "coding_mode", "sprint_minutes": 45, "volume": 20, "previous_mode": prev_mode},
        )

    def cancel_routine(self, routine_name: str) -> ActionResult:
        """Cancels an active routine and its associated Pomodoro session."""
        if routine_name not in _ROUTINE_NAMES:
            return ActionResult(False, f"Unknown routine: {routine_name}")
        with self._lock:
            self.current_routine = None
            self.pomodoros.cancel()
        return ActionResult(True, f"{_ROUTINE_NAMES[routine_name]} cancelled and focus session stopped.", {"routine": routine_name})
