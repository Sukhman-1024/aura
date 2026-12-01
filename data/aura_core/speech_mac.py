from __future__ import annotations
import logging
import queue
import subprocess
import threading
from typing import Callable

log = logging.getLogger(__name__)

DEFAULT_VOICE = "Samantha"


class MacSpeechOutput:
    """Natural, high-fidelity neural speech output using macOS native speech engine."""

    def __init__(self, voice: str = DEFAULT_VOICE, on_status: Callable[[str], None] | None = None):
        self.voice = voice
        self.on_status = on_status or (lambda s: None)
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None
        self._status = "Ready"

    def set_voice(self, voice_name: str):
        self.voice = voice_name

    def stop(self):
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        with self._lock:
            proc = self._active_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def speak(self, text: str, interrupt: bool = False):
        if not text or not text.strip():
            return
        if interrupt:
            self.stop()
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="AURA-Mac-TTS", daemon=True)
                self._thread.start()
        self._queue.put(text.strip())

    def _run(self):
        while True:
            text = self._queue.get()
            if text is None:
                break
            try:
                self.on_status("Speaking")
                proc = subprocess.Popen(
                    ["say", "-v", self.voice, text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with self._lock:
                    self._active_proc = proc
                proc.wait()
                with self._lock:
                    if self._active_proc is proc:
                        self._active_proc = None
                self.on_status("Ready")
            except Exception as exc:
                log.exception("Speech synthesis failed")
                self.on_status(f"Speech error: {exc}")
            finally:
                self._queue.task_done()

    _VOICES_CACHE: list[dict] | None = None

    @classmethod
    def get_available_voices(cls) -> list[dict]:
        """Lists only clean, natural human English voices installed on macOS (cached once)."""
        if cls._VOICES_CACHE is not None:
            return cls._VOICES_CACHE
        allowed = {"Samantha", "Aman", "Daniel", "Karen", "Moira", "Rishi", "Tara", "Ava", "Zoe", "Serena"}
        voices = []
        seen = set()
        try:
            output = subprocess.check_output(["say", "-v", "?"], text=True, timeout=3.0)
            for line in output.splitlines():
                if any(lang in line for lang in ("en_US", "en_IN", "en_GB", "en_AU")):
                    parts = line.split()
                    if len(parts) >= 2:
                        name = parts[0]
                        lang = next((p for p in parts if p.startswith("en_")), "en_US")
                        if name in allowed and name not in seen:
                            seen.add(name)
                            voices.append({"name": name, "lang": lang})
        except Exception:
            pass
        if not voices:
            voices = [{"name": "Samantha", "lang": "en_US"}]
        cls._VOICES_CACHE = voices
        return voices
