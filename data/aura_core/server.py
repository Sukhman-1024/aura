from __future__ import annotations
import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import math
import os
from pathlib import Path
import socketserver
import threading
import urllib.parse

log = logging.getLogger(__name__)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _is_within_dir(root: Path, target: Path) -> bool:
    """Safely check that target resides inside root without prefix-collision bugs."""
    try:
        return os.path.commonpath([str(root), str(target)]) == str(root)
    except ValueError:
        return False


class AuraRequestHandler(BaseHTTPRequestHandler):
    """Zero-dependency HTTP API & mtime-cached static file server for A.U.R.A. 2.0."""

    ui_dir: Path = Path(".")
    core = None
    shutdown_cb = None
    _static_cache: dict[Path, tuple[int, str, bytes]] = {}
    _ram_fallback_cache: dict[str, tuple[str, bytes]] = {}

    @classmethod
    def preload_static_files(cls):
        """Loads all UI assets into RAM so the web UI survives removable USB unplug mid-session."""
        ui_root = cls.ui_dir.resolve()
        if not ui_root.is_dir():
            return
        loaded = 0
        for p in ui_root.rglob("*"):
            if not p.is_file():
                continue
            try:
                rel = p.relative_to(ui_root).as_posix()
                ctype = _CONTENT_TYPES.get(p.suffix.lower(), "application/octet-stream")
                content = p.read_bytes()
                cls._static_cache[p] = (p.stat().st_mtime_ns, ctype, content)
                cls._ram_fallback_cache[rel] = (ctype, content)
                loaded += 1
            except Exception:
                pass
        log.info("Preloaded %d UI static assets into RAM fallback cache.", loaded)

    def log_message(self, format, *args):
        try:
            msg = format % args
            if "/api/" not in msg:
                log.debug("%s - %s", self.address_string(), msg)
        except Exception:
            pass

    def _send_json(self, data: dict, status: int = 200, head_only: bool = False):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _resolve_static_file(self, path: str) -> Path | None:
        clean_path = path.lstrip("/") or "index.html"
        ui_root = self.ui_dir.resolve()
        target_file = (ui_root / clean_path).resolve()
        if not _is_within_dir(ui_root, target_file) or not target_file.is_file():
            return None
        return target_file

    def _dispatch_get_api(self, path: str, parsed) -> dict | None:
        if path in ("/api/state", "/api/status", "/api/ping"):
            return self.core.get_system_state()
        if path == "/api/voices":
            return {"voices": self.core.get_voices(), "current": self.core.speaker.voice}
        if path == "/api/stt/status":
            return self.core.stt.get_status() if getattr(self.core, "stt", None) else {"state": "idle"}
        if path == "/api/location":
            return self.core.location.get_location() if getattr(self.core, "location", None) else {}
        if path == "/api/theme":
            return {"system_theme": self.core.handlers.get_system_theme(fresh=True)}
        if path == "/api/notes":
            return {"success": True, "documents": self.core.knowledge.list_documents()}
        if path == "/api/briefing/news":
            qs = urllib.parse.parse_qs(parsed.query)
            refresh = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
            return self.core.briefing.get_top_news(limit=5, force_refresh=refresh)
        return None

    def _serve_get_or_head(self, head_only: bool = False):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        api_payload = self._dispatch_get_api(path, parsed)
        if api_payload is not None:
            self._send_json(api_payload, head_only=head_only)
            return

        target_file = self._resolve_static_file(path)
        if target_file is None:
            clean_rel = path.lstrip("/") or "index.html"
            ram_hit = self._ram_fallback_cache.get(clean_rel)
            if ram_hit is not None:
                ctype, content = ram_hit
                try:
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(content)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return

        try:
            mtime_ns = target_file.stat().st_mtime_ns
            cached = self._static_cache.get(target_file)
            if cached and cached[0] == mtime_ns:
                _, content_type, content = cached
            else:
                content_type = _CONTENT_TYPES.get(target_file.suffix.lower(), "text/plain")
                content = target_file.read_bytes()
                self._static_cache[target_file] = (mtime_ns, content_type, content)

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if not head_only:
                self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            log.exception("Error serving file %s", target_file)
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_HEAD(self):
        self._serve_get_or_head(head_only=True)

    def do_GET(self):
        self._serve_get_or_head(head_only=False)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self._send_json({"success": False, "message": "Invalid Content-Length header."}, status=400)
            return

        if content_length < 0 or content_length > 40 * 1024 * 1024:
            self._send_json({"success": False, "message": "Request body too large."}, status=413)
            return

        post_data = self.rfile.read(content_length) if content_length > 0 else b"{}"
        try:
            payload = json.loads(post_data.decode("utf-8")) if post_data else {}
            if not isinstance(payload, dict):
                payload = {}
        except Exception:
            self._send_json({"success": False, "message": "Malformed JSON payload."}, status=400)
            return

        try:
            self._handle_post_route(path, payload)
        except (ValueError, TypeError) as exc:
            self._send_json({"success": False, "message": f"Invalid request parameter: {exc}"}, status=400)
        except Exception as exc:
            log.exception("Unhandled error in POST %s", path)
            self._send_json({"success": False, "message": f"Internal server error: {exc}"}, status=500)

    @staticmethod
    def _parse_int_id(raw_id, allow_none: bool = False) -> int | None:
        if raw_id is None or (allow_none and raw_id in ("", "all")):
            if allow_none:
                return None
            raise ValueError("Missing document id.")
        if isinstance(raw_id, bool):
            raise ValueError("Document id must be an integer.")
        val = int(raw_id)
        if val < 0:
            raise ValueError("Invalid negative document id.")
        return val

    def _handle_post_route(self, path: str, payload: dict):
        if path == "/api/query":
            self._send_json(self.core.handle_query(str(payload.get("text") or "")))
            return
        if path == "/api/briefing/news":
            refresh = bool(payload.get("refresh", False))
            self._send_json(self.core.briefing.get_top_news(limit=5, force_refresh=refresh))
            return
        if path == "/api/history/clear":
            self._send_json(self.core.clear_conversation_history())
            return
        if path == "/api/location/update":
            lat_raw, lon_raw = payload.get("lat"), payload.get("lon")
            if lat_raw is None or lon_raw is None:
                self._send_json({"success": False, "message": "Missing coordinates."}, status=400)
                return
            lat, lon = float(lat_raw), float(lon_raw)
            if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                self._send_json({"success": False, "message": "Coordinates out of valid range."}, status=400)
                return
            acc = payload.get("accuracy")
            acc_val = float(acc) if acc is not None else None
            res = self.core.location.update_from_coordinates(lat, lon, acc_val)
            self._send_json({"success": True, "location": res})
            return
        if path == "/api/routine":
            self._send_json(self.core.trigger_routine(str(payload.get("routine") or "")))
            return
        if path == "/api/routine/cancel":
            self._send_json(self.core.cancel_routine(str(payload.get("routine") or "")))
            return
        if path == "/api/timer/delete":
            res = self.core.timers.cancel(payload.get("timer_id"))
            self._send_json({"success": res.success, "message": res.message})
            return
        if path == "/api/timer/clear_all":
            res = self.core.timers.cancel_all()
            self._send_json({"success": res.success, "message": res.message})
            return
        if path == "/api/timer/cancel":
            res = self.core.timers.cancel()
            self._send_json({"success": res.success, "message": res.message})
            return
        if path == "/api/pomodoro/start":
            work_minutes = int(payload.get("work_minutes", 25))
            break_minutes = int(payload.get("break_minutes", 5))
            cycles = int(payload.get("cycles", 4))
            if work_minutes < 1 or work_minutes > 360 or break_minutes < 0 or break_minutes > 120 or cycles < 1 or cycles > 24:
                self._send_json(
                    {"success": False, "message": "Pomodoro requires work_minutes (1-360), break_minutes (0-120), and cycles (1-24)."},
                    status=400,
                )
                return
            prev_mode = self.core.routines.stop_all_active_modes()
            res = self.core.pomodoros.start(work_minutes=work_minutes, break_minutes=break_minutes, cycles=cycles)
            prefix = f"The previous mode ({prev_mode}) has been stopped. " if prev_mode else ""
            self._send_json({"success": res.success, "message": f"{prefix}{res.message}", "data": res.data})
            return
        if path == "/api/pomodoro/cancel":
            res = self.core.pomodoros.cancel()
            self._send_json({"success": res.success, "message": res.message})
            return
        if path == "/api/speak":
            self.core.speaker.speak(str(payload.get("text") or ""), interrupt=bool(payload.get("interrupt", False)))
            self._send_json({"success": True})
            return
        if path == "/api/set_voice":
            voice = str(payload.get("voice") or "")
            self.core.speaker.set_voice(voice)
            self._send_json({"success": True, "voice": voice})
            return
        if path == "/api/stt/start":
            if not getattr(self.core, "stt", None):
                self._send_json({"success": False, "state": "error", "message": "Offline STT unavailable."})
                return
            self._send_json(self.core.stt.start_listening(lang=str(payload.get("lang") or "en-US")))
            return
        if path == "/api/stt/stop":
            if not getattr(self.core, "stt", None):
                self._send_json({"success": True, "state": "idle", "final": ""})
                return
            self._send_json(self.core.stt.stop_listening())
            return
        if path == "/api/notes/upload":
            filename = Path(str(payload.get("filename") or "notes.txt")).name or "notes.txt"
            b64 = str(payload.get("content_base64") or "").strip()
            if not b64:
                self._send_json({"success": False, "message": "Empty file payload."}, status=400)
                return
            if len(b64) > 35_000_000:
                self._send_json({"success": False, "message": "File exceeds 25 MB limit."}, status=413)
                return
            try:
                raw_bytes = base64.b64decode(b64, validate=True)
            except Exception:
                self._send_json({"success": False, "message": "Invalid file encoding."}, status=400)
                return
            if len(raw_bytes) > 25 * 1024 * 1024:
                self._send_json({"success": False, "message": "File exceeds 25 MB limit."}, status=413)
                return
            self._send_json(self.core.knowledge.ingest_file(filename, raw_bytes))
            return
        if path == "/api/notes/delete":
            doc_id = self._parse_int_id(payload.get("id"), allow_none=False)
            self._send_json(self.core.knowledge.delete_document(doc_id))
            return
        if path == "/api/notes/clear":
            self._send_json(self.core.knowledge.clear_documents())
            return
        if path == "/api/notes/ask":
            mode = str(payload.get("mode") or "qa").lower()
            query = str(payload.get("query") or "").strip()
            doc_id = self._parse_int_id(payload.get("doc_id"), allow_none=True)
            if mode == "quiz":
                res = self.core.knowledge.generate_viva_quiz(self.core.llm, count=5, doc_id=doc_id, topic=query)
            elif mode == "summary":
                res = self.core.knowledge.summarize_notes(self.core.llm, doc_id=doc_id)
            else:
                res = self.core.knowledge.answer_query(query or "Summarize key points", self.core.llm, doc_id=doc_id)
            self._send_json(res)
            return
        if path == "/api/briefing/insights":
            force = bool(payload.get("refresh", True))
            res = self.core.briefing.generate_insights(llm_engine=self.core.llm, force_refresh=force)
            self._send_json(res)
            return
        if path == "/api/shutdown":
            raw_cb = getattr(type(self), "shutdown_cb", None)
            if isinstance(raw_cb, staticmethod):
                raw_cb = raw_cb.__func__
            cb = getattr(self.core, "on_shutdown", None) or raw_cb
            self._send_json({"success": True, "message": "Shutting down A.U.R.A. local server cleanly."})
            if callable(cb):
                threading.Timer(0.15, cb).start()
            return

        self._send_json({"success": False, "message": f"Endpoint '{path}' not found."}, status=404)
