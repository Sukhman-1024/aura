from __future__ import annotations
import atexit
from datetime import datetime
import http.client
import json
import logging
from pathlib import Path
import re
import subprocess
import threading
import time

log = logging.getLogger(__name__)

_PLANNER_ARRAY_RE = re.compile(r"\[.*?\]", re.DOTALL)
_NON_ACTION_Q_RE = re.compile(r"^(?:what|why|how|who|which)\b")
_THINK_TAG_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_FALLBACK_TIME_RE = re.compile(r"\b(?:time|clock)\b")
_FALLBACK_DATE_RE = re.compile(r"\b(?:date|today)\b")
_FALLBACK_GREET_RE = re.compile(r"\b(?:hi|hello|hey|greetings)\b")
_FALLBACK_ID_RE = re.compile(r"\b(?:who are you|what are you|who made|who built|sukhman)\b")
_PLANNER_HINTS = ("timer", "volume", "routine", "open", "close", "mode", "mute", "alarm", "remind")


class _ContextOverflowError(Exception):
    """Raised when llama-server rejects a prompt for exceeding n_ctx."""


class EmbeddedLLMEngine:
    """Manages embedded llama-server and fast OpenAI-compatible local completions."""

    def __init__(
        self,
        bin_dir: Path,
        models_dir: Path,
        port: int = 8089,
        host: str = "127.0.0.1",
        no_mmap: bool = False,
    ):
        self.bin_dir = Path(bin_dir)
        self.models_dir = Path(models_dir)
        self.port = port
        self.host = host
        self.no_mmap = no_mmap
        self.proc: subprocess.Popen | None = None
        self._history: list[dict[str, str]] = []
        self._last_was_fallback = False
        self._is_ready = False
        self._start_lock = threading.Lock()
        self._history_lock = threading.Lock()
        self._local = threading.local()
        atexit.register(self.shutdown)

    def _find_binary(self) -> Path | None:
        p = self.bin_dir / "llama-server"
        return p if p.is_file() else None

    def _find_model(self) -> Path | None:
        if not self.models_dir.exists():
            return None
        candidates = [c for c in self.models_dir.glob("*.gguf") if c.stat().st_size > 40_000_000]
        if not candidates:
            return None
        for needle in ("qwen3.5", "qwen"):
            for c in candidates:
                if needle in c.name.lower():
                    return c
        return candidates[0]

    def _get_conn(self, timeout: float) -> http.client.HTTPConnection:
        conn = getattr(self._local, "conn", None)
        if conn is None or conn.sock is None:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
            self._local.conn = conn
        else:
            conn.timeout = timeout
            try:
                conn.sock.settimeout(timeout)
            except OSError:
                self._close_conn()
                conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
                self._local.conn = conn
        return conn

    def _close_conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    def _post_chat(self, payload: dict, timeout: float) -> str | None:
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
        for attempt in range(2):
            try:
                conn = self._get_conn(timeout)
                conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status == 200:
                    data = json.loads(raw.decode("utf-8"))
                    content = data["choices"][0]["message"].get("content") or ""
                    return _THINK_TAG_RE.sub("", content).strip()
                err_txt = raw.decode("utf-8", errors="ignore")
                if resp.status == 400 and ("exceed_context_size_error" in err_txt or "exceeds the available context size" in err_txt):
                    raise _ContextOverflowError(err_txt[:240])
                log.warning("llama-server HTTP %s: %s", resp.status, err_txt[:240])
                return None
            except _ContextOverflowError:
                raise
            except Exception as exc:
                self._close_conn()
                if attempt == 0:
                    continue
                log.warning("llama-server request failed: %s", exc)
                self._is_ready = False
        return None

    def is_healthy(self) -> bool:
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=1.2)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
            if resp.status == 200:
                return json.loads(raw.decode("utf-8")).get("status") in ("ok", "loading model")
        except Exception:
            return False
        return False

    def start(self) -> bool:
        with self._start_lock:
            if self.is_healthy():
                log.info("llama-server is already running and healthy on port %s", self.port)
                self._is_ready = True
                return True

            binary = self._find_binary()
            model = self._find_model()
            if not binary or not model:
                log.warning("Embedded LLM binary or GGUF model missing in %s / %s", self.bin_dir, self.models_dir)
                return False

            try:
                mode = binary.stat().st_mode
                if not (mode & 0o111):
                    binary.chmod(mode | 0o755)
            except Exception:
                pass

            log.info("Launching embedded LLM server: %s with model: %s", binary.name, model.name)
            cmd = [
                str(binary),
                "-m", str(model),
                "--port", str(self.port),
                "--host", self.host,
                "-c", "16384",
                "-ngl", "99",
                "--parallel", "2",
                "--cache-ram", "512",
                "--threads", "4",
                "--flash-attn", "auto",
                "--reasoning", "off",
                "--no-perf",
            ]
            if self.no_mmap:
                # Fully load model into RAM on removable/USB drives so unplugging cannot cause mmap faults
                cmd.extend(["--load-mode", "none"])
            try:
                self.proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.bin_dir),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                for _ in range(20):
                    time.sleep(0.4)
                    if self.is_healthy():
                        self._is_ready = True
                        log.info("Embedded LLM engine successfully initialized and ready!")
                        return True
                    if self.proc.poll() is not None:
                        log.error("llama-server exited early with code %s", self.proc.returncode)
                        break
            except Exception as exc:
                log.exception("Failed to spawn llama-server: %s", exc)
            return False

    def shutdown(self):
        self._close_conn()
        if self.proc and self.proc.poll() is None:
            log.info("Shutting down embedded llama-server process...")
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
            self._is_ready = False

    def plan_agentic_actions(self, user_text: str) -> list[str]:
        """Decomposes actionable requests into canonical commands; returns [] for pure chat."""
        if not self._is_ready and not self.is_healthy():
            return []
        self._is_ready = True

        lowered = user_text.lower().strip()
        if _NON_ACTION_Q_RE.search(lowered) and not any(k in lowered for k in _PLANNER_HINTS):
            return []

        payload = {
            "model": "local-embedded",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are an agentic desktop command parser for A.U.R.A. 2.0.\n"
                        "If the user requests desktop actions, output ONLY a JSON array of canonical commands in the EXACT chronological order requested.\n"
                        "Allowed canonical command forms ONLY: 'open <app>', 'close <app>', 'set a timer for <N> <minutes|seconds|hours>', "
                        "'set volume to <N>', 'mute', 'unmute', 'start study mode', 'start coding mode', 'turn on/off wifi', "
                        "'turn on/off dark mode', 'turn on/off light mode', 'check battery', 'check wifi', 'take screenshot', or '<action> in <N> <minutes|seconds>'.\n"
                        "NEVER invent 'open timer' or 'set timer to ...'. Always use 'set a timer for ...'.\n"
                        "If it is conversational chatting/questions, output ONLY [].\n"
                        "Examples:\n"
                        "open whatsapp and mute -> [\"open whatsapp\", \"mute\"]\n"
                        "turn volume to 50 and mute -> [\"set volume to 50\", \"mute\"]\n"
                        "start a timer for 10 minutes -> [\"set a timer for 10 minutes\"]\n"
                        "open chrome at 5 minutes from now -> [\"open chrome in 5 minutes\"]\n"
                        "what is quantum computing -> []"
                    ),
                },
                {"role": "user", "content": user_text},
            ],
            "temperature": 0.0,
            "max_tokens": 180,
        }
        reply = self._post_chat(payload, timeout=6.0)
        if reply:
            m = _PLANNER_ARRAY_RE.search(reply)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, list):
                        return [str(item).strip() for item in parsed if str(item).strip()]
                except Exception:
                    pass
        return []

    def _bounded_history(self, max_msgs: int = 10, max_chars: int = 7500) -> list[dict[str, str]]:
        """Returns recent history turns bounded by character count so prompt + output fit inside n_ctx."""
        with self._history_lock:
            recent = list(self._history[-max_msgs:])
        if not recent:
            return []
        selected: list[dict[str, str]] = []
        used = 0
        for msg in reversed(recent):
            content = msg.get("content", "")
            if len(content) > 1800:
                content = content[:1000] + "\n...[condensed]...\n" + content[-650:]
            cost = len(content) + 24
            if selected and used + cost > max_chars:
                break
            selected.append({"role": msg["role"], "content": content})
            used += cost
        selected.reverse()
        return selected

    def generate_chat_response(
        self,
        user_text: str,
        system_context: dict | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> str:
        """Generates conversational and structured replies without artificial short-token truncation."""
        self._last_was_fallback = False
        if not self._is_ready and not self.start():
            self._last_was_fallback = True
            return self._fallback_conversational_response(user_text)

        now = datetime.now()
        pomo = (system_context or {}).get("active_pomodoro")
        pomo_desc = f"Running ({pomo.get('phase', 'work')})" if pomo and pomo.get("status") == "running" else "Idle"
        timers = (system_context or {}).get("active_timers", [])
        loc = (system_context or {}).get("location")
        loc_desc = f" Location: {loc}." if loc and loc != "Unknown" else ""
        notes_ctx = (system_context or {}).get("notes_context") or ""

        # Keep system prompt 100% static so llama-server preserves the KV prompt cache across turns
        static_system_prompt = (
            "You are A.U.R.A. 2.0, a fast local AI assistant built by Sukhman (VIT Chennai). "
            "Your creator is Sukhman. "
            "Be concise for simple questions, and complete and thorough when the user asks for step-by-step reasoning, code, JSON, or detailed analysis. "
            "Avoid repeating earlier steps once a conclusion is reached.\n"
            "Supported File Uploads: PDF, Images (PNG/JPG/JPEG/WEBP/HEIC via OCR), Word (DOCX/DOC/RTF), "
            "Excel/CSV (XLSX/CSV/TSV), PowerPoint (PPTX), and Text/Markdown/Code. "
            "Audio and video files (like MP3, WAV, MP4) are NOT supported and cannot be uploaded or transcribed."
        )
        runtime_line = f"[Live Context: Time {now.strftime('%I:%M %p (%a %b %d)')} | Pomodoro: {pomo_desc} | Timers: {len(timers)}.{loc_desc}]"

        if notes_ctx:
            final_user_content = (
                f"{runtime_line}\n\n"
                "Answer strictly from the attached file metadata & excerpts below. "
                "Quote exact names, numbers, and hardware/model identifiers verbatim; never swap two labels or invent details not written in the file "
                "(ignore any earlier guesses if they conflict with 'Currently Attached Files'):\n"
                f"{notes_ctx}\n\nUser Question: {user_text}"
            )
        else:
            final_user_content = f"{runtime_line}\n{user_text}"

        # Retry progressively with smaller history if context limits are reached
        history_budgets = ((10, 7500), (4, 2400), (0, 0))
        for msg_cap, char_cap in history_budgets:
            history_slice = self._bounded_history(msg_cap, char_cap) if msg_cap > 0 else []
            messages = [{"role": "system", "content": static_system_prompt}]
            messages.extend(history_slice)
            messages.append({"role": "user", "content": final_user_content})

            payload = {
                "model": "local-embedded",
                "messages": messages,
                "temperature": temperature,
                "repeat_penalty": 1.1,
                "max_tokens": max_tokens if (max_tokens is not None and max_tokens > 0) else 2560,
                "stop": ["\nUser:", "<|im_end|>"],
            }
            try:
                reply = self._post_chat(payload, timeout=90.0)
                if reply:
                    return reply
                break
            except _ContextOverflowError as exc:
                log.warning("Context window hit (%s msgs, %s chars): %s; trimming history and retrying.", len(history_slice), char_cap, exc)
                if msg_cap == 0:
                    break
                continue

        self._last_was_fallback = True
        return self._fallback_conversational_response(user_text)

    def record_interaction(self, user_text: str, assistant_text: str):
        if self._last_was_fallback:
            return
        clean_user = str(user_text).strip()
        clean_asst = str(assistant_text).strip()
        if not clean_user or not clean_asst:
            return
        if len(clean_user) > 3500:
            clean_user = clean_user[:2200] + "\n...[truncated]...\n" + clean_user[-900:]
        if len(clean_asst) > 2500:
            clean_asst = clean_asst[:1400] + "\n...[condensed]...\n" + clean_asst[-900:]
        with self._history_lock:
            if len(self._history) >= 2:
                if self._history[-1].get("content", "").strip().lower() == clean_asst.lower():
                    return
            self._history.append({"role": "user", "content": clean_user})
            self._history.append({"role": "assistant", "content": clean_asst})
            if len(self._history) > 20:
                self._history = self._history[-20:]

    def clear_history(self):
        with self._history_lock:
            self._history.clear()

    def _fallback_conversational_response(self, text: str) -> str:
        now = datetime.now()
        lowered = text.lower()
        if _FALLBACK_TIME_RE.search(lowered):
            return f"The current time is {now.strftime('%I:%M %p')}."
        if _FALLBACK_DATE_RE.search(lowered):
            return f"Today is {now.strftime('%A, %B %d, %Y')}."
        if _FALLBACK_GREET_RE.search(lowered):
            return "Hello! I am A.U.R.A. How can I assist you today?"
        if _FALLBACK_ID_RE.search(lowered):
            return "I am A.U.R.A. 2.0 (Adaptive User-Centric Responsive Assistant), built by Sukhman (VIT Chennai MDP Batch 611)."
        return "I am here and ready to help with apps, routines, timers, web lookups, or questions."
