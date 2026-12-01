from __future__ import annotations
import json
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

log = logging.getLogger(__name__)


class MacSpeechRecognizer:
    """100% offline Apple on-device Speech.framework recognizer using AURASpeech.app."""

    def __init__(self, speech_app_path: Path | None = None):
        default_app = Path(__file__).resolve().parent.parent / "bin" / "AURASpeech.app"
        self.speech_app = Path(speech_app_path) if speech_app_path else default_app
        self._lock = threading.Lock()
        self._session_seq = 0
        self._state = "idle"  # idle | starting | listening | done | error
        self._partial = ""
        self._final = ""
        self._error = ""
        self._error_code = ""
        self._proc: subprocess.Popen | None = None
        self._tmp_dir: Path | None = None
        self._events_path: Path | None = None
        self._stop_flag_path: Path | None = None
        self._monitor_thread: threading.Thread | None = None

    def is_available(self) -> bool:
        exe = self.speech_app / "Contents" / "MacOS" / "AURASpeech"
        return self.speech_app.is_dir() and exe.is_file()

    def _cleanup_dir(self, path: Path | None):
        if path and path.exists():
            shutil.rmtree(path, ignore_errors=True)

    def _parse_events(self, events_path: Path, seq: int):
        if not events_path.is_file():
            return
        try:
            lines = events_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        with self._lock:
            if seq != self._session_seq:
                return
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                kind = ev.get("event")
                if kind == "listening":
                    if self._state == "starting":
                        self._state = "listening"
                elif kind == "partial":
                    self._partial = str(ev.get("text") or "").strip()
                    if self._state == "starting":
                        self._state = "listening"
                elif kind == "final":
                    txt = str(ev.get("text") or "").strip()
                    self._final = txt or self._partial
                    self._state = "done"
                elif kind == "error":
                    self._error = str(ev.get("message") or "Offline speech recognition error.")
                    self._error_code = str(ev.get("code") or "error")
                    self._state = "error"

    def _monitor_session(self, seq: int, proc: subprocess.Popen, events_path: Path, tmp_dir: Path):
        try:
            while True:
                self._parse_events(events_path, seq)
                with self._lock:
                    done = (seq != self._session_seq) or (self._state in ("done", "error"))
                if done:
                    break
                if proc.poll() is not None:
                    # Wait briefly in case LaunchServices flushed final line right before exit
                    time.sleep(0.08)
                    self._parse_events(events_path, seq)
                    with self._lock:
                        if seq == self._session_seq and self._state not in ("done", "error"):
                            if self._partial:
                                self._final = self._partial
                                self._state = "done"
                            else:
                                self._error = self._error or "No speech captured."
                                self._error_code = self._error_code or "no-speech"
                                self._state = "done" if not self._error else "done"
                    break
                time.sleep(0.08)
        finally:
            try:
                if proc.poll() is None:
                    proc.wait(timeout=1.5)
            except Exception:
                pass
            self._cleanup_dir(tmp_dir)
            with self._lock:
                if self._tmp_dir == tmp_dir:
                    self._tmp_dir = None
                if self._proc is proc:
                    self._proc = None

    def start_listening(self, lang: str = "en-US") -> dict:
        if not self.is_available():
            return {
                "success": False,
                "state": "error",
                "error_code": "unavailable",
                "message": "Offline AURASpeech.app helper was not found.",
            }

        self.stop_listening()

        tmp_dir = Path(tempfile.mkdtemp(prefix="aura_stt_"))
        events_path = tmp_dir / "events.jsonl"
        stop_flag_path = tmp_dir / "stop.flag"
        events_path.write_text("", encoding="utf-8")

        with self._lock:
            self._session_seq += 1
            seq = self._session_seq
            self._state = "starting"
            self._partial = ""
            self._final = ""
            self._error = ""
            self._error_code = ""
            self._tmp_dir = tmp_dir
            self._events_path = events_path
            self._stop_flag_path = stop_flag_path

        cmd = [
            "/usr/bin/open", "-g", "-n", "-W",
            str(self.speech_app),
            "--args",
            "--live",
            "--out", str(events_path),
            "--stop-flag", str(stop_flag_path),
            "--lang", lang or "en-US",
        ]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            self._cleanup_dir(tmp_dir)
            with self._lock:
                self._state = "error"
                self._error = f"Could not launch offline speech recognizer: {exc}"
                self._error_code = "launch-error"
            return {"success": False, "state": "error", "error_code": "launch-error", "message": self._error}

        with self._lock:
            self._proc = proc

        mon = threading.Thread(
            target=self._monitor_session,
            args=(seq, proc, events_path, tmp_dir),
            name=f"AURA-STT-{seq}",
            daemon=True,
        )
        with self._lock:
            self._monitor_thread = mon
        mon.start()

        # Wait briefly (~1.0s) so early permission / no-on-device errors surface immediately
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            with self._lock:
                st = self._state
                if st in ("listening", "done", "error"):
                    break
            time.sleep(0.05)

        status = self.get_status()
        status["success"] = status["state"] != "error"
        if not status["success"]:
            status["message"] = status["error"]
        return status

    def get_status(self) -> dict:
        with self._lock:
            seq = self._session_seq
            ep = self._events_path
        if ep is not None:
            self._parse_events(ep, seq)
        with self._lock:
            return {
                "success": True,
                "state": self._state,
                "partial": self._partial,
                "final": self._final,
                "error": self._error,
                "error_code": self._error_code,
            }

    def stop_listening(self) -> dict:
        with self._lock:
            stop_flag = self._stop_flag_path
            proc = self._proc
            st = self._state
            seq = self._session_seq
        if stop_flag and st in ("starting", "listening"):
            try:
                stop_flag.write_text("stop", encoding="utf-8")
            except OSError:
                pass
            deadline = time.monotonic() + 1.4
            while time.monotonic() < deadline:
                self._parse_events(self._events_path, seq) if self._events_path else None
                with self._lock:
                    if seq != self._session_seq or self._state in ("done", "error", "idle"):
                        break
                time.sleep(0.05)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

        with self._lock:
            final_txt = self._final or self._partial
            err = self._error
            err_code = self._error_code
            self._session_seq += 1
            self._state = "idle"
            self._partial = ""
            self._final = ""
            self._error = ""
            self._error_code = ""
            self._events_path = None
            self._stop_flag_path = None
            tmp = self._tmp_dir
            self._tmp_dir = None
        self._cleanup_dir(tmp)
        return {
            "success": not bool(err),
            "state": "error" if err else "done",
            "final": final_txt,
            "error": err,
            "error_code": err_code,
        }

    def transcribe_file(self, audio_path: Path, lang: str = "en-US") -> dict:
        """100% offline transcription of an audio file using Apple on-device Speech.framework."""
        if not self.is_available():
            return {"success": False, "text": "", "error": "AURASpeech.app not found."}
        if not Path(audio_path).is_file():
            return {"success": False, "text": "", "error": "Audio file not found."}
        with tempfile.TemporaryDirectory(prefix="aura_stt_file_") as td:
            out_path = Path(td) / "events.jsonl"
            try:
                subprocess.run(
                    [
                        "/usr/bin/open", "-g", "-n", "-W",
                        str(self.speech_app),
                        "--args",
                        "--file", str(Path(audio_path).resolve()),
                        "--out", str(out_path),
                        "--lang", lang or "en-US",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=25.0,
                    check=False,
                )
                if out_path.is_file():
                    for line in out_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        ev = json.loads(line)
                        if ev.get("event") == "final":
                            return {"success": True, "text": str(ev.get("text") or "").strip()}
                        if ev.get("event") == "error":
                            return {"success": False, "text": "", "error": str(ev.get("message") or ""), "error_code": ev.get("code")}
            except Exception as exc:
                return {"success": False, "text": "", "error": str(exc)}
        return {"success": False, "text": "", "error": "No transcript generated."}
