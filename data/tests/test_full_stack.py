#!/usr/bin/env python3
"""
A.U.R.A. 2.0 — Comprehensive Self-Cleaning Full-Stack Verification Suite.

Re-run standalone against the live server (`http://127.0.0.1:2872`):
    cd /Users/sukhman/Documents/MDP/Mac/data && python3 -m unittest tests/test_full_stack.py -v
or directly:
    python3 /Users/sukhman/Documents/MDP/Mac/data/tests/test_full_stack.py
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

DATA_DIR = Path(__file__).resolve().parent.parent
UI_DIR = DATA_DIR / "ui"
DB_PATH = DATA_DIR / "aura.sqlite3"
BASE_URL = os.environ.get("AURA_BASE_URL", "http://127.0.0.1:2872")

if str(DATA_DIR) not in sys.path:
    sys.path.insert(0, str(DATA_DIR))


def _http(method: str, path: str, payload: dict | None = None, raw_body: bytes | None = None, timeout: float = 45.0) -> tuple[int, dict[str, str], bytes]:
    data = raw_body
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw_body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def _get_json(path: str) -> tuple[int, dict]:
    code, _, raw = _http("GET", path)
    return code, json.loads(raw.decode("utf-8"))


def _post_json(path: str, payload: dict | None = None, raw_body: bytes | None = None) -> tuple[int, dict]:
    code, _, raw = _http("POST", path, payload=payload if raw_body is None else None, raw_body=raw_body)
    return code, json.loads(raw.decode("utf-8"))


def _make_minimal_pdf(text: str) -> bytes:
    """Builds a minimal valid single-page PDF readable by pypdf using pure Python stdlib."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 14 Tf\n72 720 Td\n({escaped}) Tj\nET\n".encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)


def _make_sample_docx(paragraph_text: str, table_row: tuple[str, str]) -> bytes:
    import io
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph(paragraph_text)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Field"
    tbl.cell(0, 1).text = "Value"
    tbl.cell(1, 0).text = table_row[0]
    tbl.cell(1, 1).text = table_row[1]
    doc.save(buf)
    return buf.getvalue()


def _make_sample_xlsx(sheet_name: str, rows: list[list[str]]) -> bytes:
    import io
    import openpyxl

    buf = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for r in rows:
        ws.append(r)
    wb.save(buf)
    return buf.getvalue()


def _make_sample_pptx(slides: list[tuple[str, str]]) -> bytes:
    import io
    from pptx import Presentation

    buf = io.BytesIO()
    prs = Presentation()
    layout = prs.slide_layouts[1]
    for title, body in slides:
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    prs.save(buf)
    return buf.getvalue()


def _make_ocr_png(text: str) -> bytes:
    import io
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (760, 220), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = None
    for fpath in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/SFNSMono.ttf",
    ):
        if Path(fpath).is_file():
            try:
                font = ImageFont.truetype(fpath, 44)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    draw.text((36, 82), text, fill=(0, 0, 0), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class AuraFullStackTestBase(unittest.TestCase):
    """Captures pre-test DB watermarks & host settings so tests restore a spotless workspace."""

    @classmethod
    def setUpClass(cls):
        try:
            code, _ = _get_json("/api/state")
            if code != 200:
                raise RuntimeError(f"Unexpected status {code}")
        except Exception as exc:
            raise unittest.SkipTest(f"Live AURA server not reachable at {BASE_URL}: {exc}")

        cls._orig_vol = cls._read_system_volume()
        _, voices = _get_json("/api/voices")
        cls._orig_voice = voices.get("current")

        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            cls._max_act_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM activity_log").fetchone()[0]
            cls._orig_llm_rows = [
                tuple(r)
                for r in conn.execute(
                    "SELECT id, timestamp, user_text, intent, success, message FROM activity_log WHERE intent = 'llm_chat' AND id <= ?",
                    (cls._max_act_id,),
                ).fetchall()
            ]
            cls._orig_doc_ids = {r[0] for r in conn.execute("SELECT id FROM notes_documents").fetchall()}
            cls._orig_timer_ids = {r[0] for r in conn.execute("SELECT id FROM timers").fetchall()}
            cls._orig_rem_ids = {r[0] for r in conn.execute("SELECT id FROM reminders").fetchall()}
            cls._orig_pomo_ids = {r[0] for r in conn.execute("SELECT id FROM pomodoros").fetchall()}

    @classmethod
    def tearDownClass(cls):
        # Stop any active test routines/timers/pomodoros via API first
        try:
            _post_json("/api/routine/cancel", {"routine": "study_mode"})
            _post_json("/api/routine/cancel", {"routine": "coding_mode"})
            _post_json("/api/pomodoro/cancel", {})
            _post_json("/api/timer/clear_all", {})
            if getattr(cls, "_orig_voice", None):
                _post_json("/api/set_voice", {"voice": cls._orig_voice})
        except Exception:
            pass

        if getattr(cls, "_orig_vol", None) is not None:
            try:
                subprocess.run(
                    ["osascript", "-e", f"set volume output volume {int(cls._orig_vol)}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
            except Exception:
                pass

        # Clean up any DB rows inserted during the test suite without touching screen_time_*
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute("DELETE FROM activity_log WHERE id > ?", (cls._max_act_id,))
                if getattr(cls, "_orig_llm_rows", None):
                    conn.executemany(
                        "INSERT OR IGNORE INTO activity_log (id, timestamp, user_text, intent, success, message) VALUES (?, ?, ?, ?, ?, ?)",
                        cls._orig_llm_rows,
                    )

                cur_docs = {r[0] for r in conn.execute("SELECT id FROM notes_documents").fetchall()}
                for did in cur_docs - cls._orig_doc_ids:
                    conn.execute("DELETE FROM notes_documents WHERE id = ?", (did,))
                    conn.execute("DELETE FROM notes_chunks_fts WHERE doc_id = ?", (did,))

                cur_timers = {r[0] for r in conn.execute("SELECT id FROM timers").fetchall()}
                for tid in cur_timers - cls._orig_timer_ids:
                    conn.execute("DELETE FROM timers WHERE id = ?", (tid,))

                cur_rems = {r[0] for r in conn.execute("SELECT id FROM reminders").fetchall()}
                for rid in cur_rems - cls._orig_rem_ids:
                    conn.execute("DELETE FROM reminders WHERE id = ?", (rid,))

                cur_pomos = {r[0] for r in conn.execute("SELECT id FROM pomodoros").fetchall()}
                for pid in cur_pomos - cls._orig_pomo_ids:
                    conn.execute("DELETE FROM pomodoros WHERE id = ?", (pid,))

                conn.commit()
        except Exception:
            pass

    @staticmethod
    def _read_system_volume() -> int | None:
        try:
            out = subprocess.check_output(
                ["osascript", "-e", "output volume of (get volume settings)"],
                text=True,
                timeout=2.0,
            )
            return int(out.strip())
        except Exception:
            return None


class TestServerAndAPIContracts(AuraFullStackTestBase):
    def test_static_and_head_and_cors_routes(self):
        for route, expected_ct in (
            ("/", "text/html"),
            ("/index.html", "text/html"),
            ("/style.css", "text/css"),
            ("/app.js", "application/javascript"),
            ("/reset_studio.js", "application/javascript"),
        ):
            code, hdrs, body = _http("GET", route)
            self.assertEqual(code, 200, f"GET {route} failed")
            self.assertIn(expected_ct, hdrs.get("content-type", ""))
            self.assertGreater(len(body), 100)

        code, hdrs, body = _http("HEAD", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(hdrs.get("content-length", "0")), 10)

        code, _, _ = _http("OPTIONS", "/api/query")
        self.assertEqual(code, 204)

        for bad_path in ("/../aura.sqlite3", "/%2e%2e/aura.sqlite3", "/does_not_exist_12345.html"):
            c, _, _ = _http("GET", bad_path)
            self.assertEqual(c, 404, f"Expected 404 for {bad_path}, got {c}")

    def test_get_api_endpoints(self):
        for path, required_keys in (
            ("/api/state", ("active_timers", "active_pomodoro", "active_routine", "screen_time", "system_theme", "alerts")),
            ("/api/status", ("active_timers", "screen_time")),
            ("/api/ping", ("active_timers",)),
            ("/api/voices", ("voices", "current")),
            ("/api/location", ("timezone",)),
            ("/api/theme", ("system_theme",)),
            ("/api/notes", ("success", "documents")),
            ("/api/briefing/news", ("feed_name", "items")),
        ):
            c, data = _get_json(path)
            self.assertEqual(c, 200, f"GET {path} failed")
            for k in required_keys:
                self.assertIn(k, data, f"{path} missing key '{k}'")

    def test_post_validation_and_error_contracts(self):
        # Malformed JSON
        c, d = _post_json("/api/query", raw_body=b"{not json")
        self.assertEqual(c, 400)
        self.assertFalse(d.get("success", True))

        # Unknown POST endpoint
        c, d = _post_json("/api/nonexistent_route", {})
        self.assertEqual(c, 404)
        self.assertFalse(d.get("success", True))

        # Empty query string
        c, d = _post_json("/api/query", {"text": "   "})
        self.assertEqual(c, 200)
        self.assertFalse(d["success"])

        # Location coordinate validation
        for bad_loc in (
            {},
            {"lat": "bad", "lon": 80.2},
            {"lat": 95.0, "lon": 80.2},
            {"lat": 13.0, "lon": 185.0},
        ):
            c, d = _post_json("/api/location/update", bad_loc)
            self.assertEqual(c, 400, f"Expected 400 for {bad_loc}, got {c}: {d}")

        # Pomodoro parameter bounds
        for bad_pomo in (
            {"work_minutes": "abc"},
            {"work_minutes": 0},
            {"work_minutes": 361},
            {"work_minutes": 25, "break_minutes": -1},
            {"work_minutes": 25, "cycles": 0},
            {"work_minutes": 25, "cycles": 25},
        ):
            c, d = _post_json("/api/pomodoro/start", bad_pomo)
            self.assertEqual(c, 400, f"Expected 400 for {bad_pomo}, got {c}")

        # Notes delete/ask/upload validation
        for bad_del in ({}, {"id": "abc"}, {"id": True}, {"id": -1}):
            c, _ = _post_json("/api/notes/delete", bad_del)
            self.assertEqual(c, 400, f"Expected 400 for delete {bad_del}")

        c, _ = _post_json("/api/notes/ask", {"mode": "qa", "doc_id": -3})
        self.assertEqual(c, 400)

        c, _ = _post_json("/api/notes/upload", {"filename": "x.txt", "content_base64": ""})
        self.assertEqual(c, 400)

        c, _ = _post_json("/api/notes/upload", {"filename": "x.txt", "content_base64": "not!valid!b64!"})
        self.assertEqual(c, 400)

        # >35 MB base64 rejected pre-decode without OOM spike
        huge_b64 = b'{"filename":"big.txt","content_base64":"' + (b"A" * 35_000_100) + b'"}'
        c, d = _post_json("/api/notes/upload", raw_body=huge_b64)
        self.assertEqual(c, 413, f"Expected 413 for >35MB b64, got {c}: {d}")

        # Speak & voice endpoints
        c, d = _post_json("/api/speak", {"text": "", "interrupt": True})
        self.assertEqual(c, 200)
        self.assertTrue(d["success"])

        c, d = _post_json("/api/set_voice", {"voice": "Samantha"})
        self.assertEqual(c, 200)
        self.assertTrue(d["success"])

        # Briefing POST endpoints
        c, d = _post_json("/api/briefing/news", {"refresh": False})
        self.assertEqual(c, 200)
        self.assertIn("items", d)

        c, d = _post_json("/api/briefing/insights", {"refresh": False})
        self.assertEqual(c, 200)
        self.assertTrue(d["success"])

    def test_timer_and_pomodoro_api_lifecycle(self):
        c, d = _post_json("/api/pomodoro/start", {"work_minutes": 25, "break_minutes": 5, "cycles": 2})
        self.assertEqual(c, 200)
        self.assertTrue(d["success"])

        _, st = _get_json("/api/state")
        self.assertIsNotNone(st["active_pomodoro"])
        self.assertEqual(st["active_pomodoro"]["total_cycles"], 2)

        c, d = _post_json("/api/pomodoro/cancel", {})
        self.assertEqual(c, 200)
        self.assertTrue(d["success"])

        c, d = _post_json("/api/timer/delete", {"timer_id": "missing99"})
        self.assertEqual(c, 200)
        self.assertFalse(d["success"])


class TestEndToEndNLUAndCommands(AuraFullStackTestBase):
    def _ask(self, text: str) -> dict:
        c, d = _post_json("/api/query", {"text": text})
        self.assertEqual(c, 200, f"Query failed HTTP {c} for '{text}'")
        return d

    def test_greetings_identity_and_math(self):
        d = self._ask("hello aura")
        self.assertEqual(d["intent"], "greeting")

        d = self._ask("who made you")
        self.assertEqual(d["intent"], "identity_query")
        self.assertIn("Sukhman", d["message"])

        d = self._ask("what is 25% of 400")
        self.assertEqual(d["intent"], "math_query")
        self.assertIn("100", d["message"])

        d = self._ask("what is 10 / 0")
        self.assertEqual(d["intent"], "math_query")
        self.assertFalse(d["success"])

        d = self._ask("what is 1 + 2 +")
        self.assertEqual(d["intent"], "math_query")
        self.assertFalse(d["success"])

    def test_time_date_location_and_system_status(self):
        self.assertEqual(self._ask("what is the date today")["intent"], "date_query")
        self.assertEqual(self._ask("what day is it")["intent"], "day_query")

        tl = self._ask("what is the time in London")
        self.assertEqual(tl["intent"], "time_query")
        self.assertIn("london", tl["message"].lower())

        loc = self._ask("where am i")
        self.assertEqual(loc["intent"], "location_query")

        bat = self._ask("check battery")
        self.assertEqual(bat["intent"], "get_battery")
        self.assertNotIn("((", bat["message"])

        wifi = self._ask("wifi status")
        self.assertEqual(wifi["intent"], "wifi_status")
        self.assertTrue(wifi["success"])

        bt = self._ask("bluetooth status")
        self.assertEqual(bt["intent"], "bluetooth_status")
        self.assertTrue(bt["success"])

        vol = self._ask("volume status")
        self.assertEqual(vol["intent"], "volume_status")
        self.assertIn("%", vol["message"])

        thm = self._ask("what theme am i in")
        self.assertEqual(thm["intent"], "theme_check")
        self.assertIn(thm.get("ui_theme"), ("dark", "light"))

        st = self._ask("check my screen time")
        self.assertEqual(st["intent"], "screen_time_query")

    def test_timers_reminders_delayed_and_routines(self):
        # Timer create & close + stop
        t1 = self._ask("start a timer for 10 minutes")
        self.assertEqual(t1["intent"], "set_timer")
        self.assertTrue(t1["success"])
        self.assertEqual(self._ask("close timer")["intent"], "cancel_timer")

        t2 = self._ask("set a timer for 5 minutes")
        self.assertTrue(t2["success"])
        s2 = self._ask("stop")
        self.assertEqual(s2["intent"], "clear_all_timers")

        # Valid future reminder creates both timer & reminder cleanly (cleaned in tearDownClass)
        rem_ok = self._ask("remind me to drink water in 10 minutes")
        self.assertEqual(rem_ok["intent"], "create_reminder")
        self.assertTrue(rem_ok["success"])
        self.assertEqual(self._ask("close timer")["intent"], "cancel_timer")

        # Invalid boundary rejections
        self.assertFalse(self._ask("start 0 minute pomodoro")["success"])
        self.assertFalse(self._ask("remind me to test in 0 minutes")["success"])
        self.assertFalse(self._ask("set an alarm for 25:99")["success"])
        self.assertFalse(self._ask("remind me to test at 25:99")["success"])

        # Delayed command cancellation aborts underlying scheduled action
        del_cmd = self._ask("check battery in 2 minutes")
        self.assertEqual(del_cmd["intent"], "delayed_command")
        self.assertTrue(del_cmd["success"])
        cancel_del = self._ask("close timer")
        self.assertEqual(cancel_del["intent"], "cancel_timer")
        self.assertTrue(cancel_del["success"])

        # Routine study_mode & coding_mode + clean stop
        r1 = self._ask("start study mode")
        self.assertEqual(r1["intent"], "routine_study_mode")
        self.assertTrue(r1["success"])
        r1_off = self._ask("cancel study mode")
        self.assertEqual(r1_off["intent"], "routine_cancel")

        r2 = self._ask("start coding mode")
        self.assertEqual(r2["intent"], "routine_coding_mode")
        r2_stop = self._ask("stop")
        self.assertEqual(r2_stop["intent"], "cancel_routine")

    def test_compound_commands_and_pronoun_followup(self):
        comp = self._ask("check battery and wifi status")
        self.assertEqual(comp["intent"], "multi_step")
        self.assertTrue(comp["success"])
        self.assertIn("battery", comp["message"].lower())
        self.assertTrue("wi-fi" in comp["message"].lower() or "wifi" in comp["message"].lower())

        # Safe Calculator open -> close it -> reopen it -> close it
        op = self._ask("open Calculator")
        self.assertEqual(op["intent"], "open_app")
        self.assertTrue(op["success"])
        time.sleep(0.4)

        cl = self._ask("close it")
        self.assertEqual(cl["intent"], "close_app")
        self.assertTrue(cl["success"])
        time.sleep(0.3)

        ro = self._ask("reopen it")
        self.assertEqual(ro["intent"], "open_app")
        self.assertTrue(ro["success"])
        time.sleep(0.3)

        cl2 = self._ask("close Calculator")
        self.assertEqual(cl2["intent"], "close_app")

    def test_hallucination_guards_and_live_web(self):
        for info_q in (
            "explain how to set a timer for 5 minutes",
            "how do i turn on bluetooth",
            "what is dark mode",
            "how does a battery work",
        ):
            resp = self._ask(info_q)
            self.assertEqual(resp["intent"], "llm_chat", f"'{info_q}' misrouted to {resp['intent']}")

        # Never leave timer from informational query
        _, state = _get_json("/api/state")
        self.assertEqual(state["active_timers"], [])

        # Media upload/transcription capability guard
        for unsup in ("can you transcribe meeting.mp3", "upload video.mp4 file"):
            resp = self._ask(unsup)
            self.assertEqual(resp["intent"], "file_capabilities")
            self.assertIn("not supported", resp["message"].lower())

        # Weather & Live web search
        w = self._ask("weather in NY")
        self.assertEqual(w["intent"], "weather_query")
        self.assertTrue("ny" in w["message"].lower() or "unable to fetch" in w["message"].lower())

        pm = self._ask("who is the current prime minister of india")
        self.assertEqual(pm["intent"], "live_web")
        self.assertGreater(len(pm["message"]), 15)


class TestMultiFormatFileIngestionAndRAG(AuraFullStackTestBase):
    def test_upload_grounding_across_all_formats_and_purge(self):
        # Verify unsupported .mp3 and empty .txt rejections
        c, d_mp3 = _post_json("/api/notes/upload", {
            "filename": "clip.mp3",
            "content_base64": base64.b64encode(b"ID3\x03\x00dummy_mp3").decode(),
        })
        self.assertEqual(c, 200)
        self.assertFalse(d_mp3["success"])

        c, d_empty = _post_json("/api/notes/upload", {
            "filename": "blank.txt",
            "content_base64": base64.b64encode(b"   \n ").decode(),
        })
        self.assertEqual(c, 200)
        self.assertFalse(d_empty["success"])

        samples: dict[str, bytes] = {
            "orion_spec.txt": b"Project Orion runs on an STM32H743 microcontroller clocked at 480 MHz with Bosch BME688 gas sensing.\n",
            "calibration.csv": b"sensor_id,reading,unit\nCalibCode_9914,42.5,kPa\n",
            "config_test.json": json.dumps({"firmware_version": "4.7.2-rc9", "baud_rate": 921600}).encode("utf-8"),
            "helper_aura.py": b"def compute_aura_checksum():\n    return 7731\n",
            "budget_brief.pdf": _make_minimal_pdf("Total hardware allocation for Phase Beta is 18500 INR."),
            "minutes_test.docx": _make_sample_docx("Design review approved on Monday.", ("Lead Reviewer", "Dr. Kavitha Nair")),
            "parts_cost.xlsx": _make_sample_xlsx("Components", [["Part", "Cost"], ["LiFePO4 Cell 32700", "450 INR"]]),
            "telemetry_deck.pptx": _make_sample_pptx([
                ("Smart Desk Telemetry", "Overview of sensors"),
                ("Performance Target", "Target end-to-end latency under 180 ms"),
            ]),
            "vision_tag.png": _make_ocr_png("AURA VISION 9042"),
        }

        doc_ids: dict[str, int] = {}
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            for fname, raw in samples.items():
                # Write temporary file on disk to ensure real on-disk byte parity, then upload
                fpath = tmp / fname
                fpath.write_bytes(raw)
                c, res = _post_json("/api/notes/upload", {
                    "filename": fname,
                    "content_base64": base64.b64encode(fpath.read_bytes()).decode("ascii"),
                })
                self.assertEqual(c, 200, f"HTTP failure uploading {fname}")
                self.assertTrue(res.get("success"), f"Ingest failed for {fname}: {res}")
                doc_ids[fname] = int(res["document"]["id"])

        _, docs_res = _get_json("/api/notes")
        uploaded_names = {d["filename"] for d in docs_res["documents"]}
        self.assertTrue(set(samples.keys()).issubset(uploaded_names))

        # Verify exact fact retrieval across distinct formats via /api/notes/ask (scoped & unscoped)
        checks = [
            ("orion_spec.txt", "What microcontroller clock frequency and gas sensor are in my notes?", ("480", "BME688")),
            ("calibration.csv", "What is CalibCode_9914 reading?", ("42.5",)),
            ("config_test.json", "What firmware_version is configured?", ("4.7.2",)),
            ("helper_aura.py", "What value does compute_aura_checksum return?", ("7731",)),
            ("budget_brief.pdf", "What is the Phase Beta hardware allocation?", ("18500", "18,500")),
            ("minutes_test.docx", "Who is the Lead Reviewer?", ("Kavitha",)),
            ("parts_cost.xlsx", "What is the cost of LiFePO4 Cell 32700?", ("450",)),
            ("telemetry_deck.pptx", "What is the target latency in slide 2?", ("180",)),
        ]
        for fname, query, expected_terms in checks:
            c, qres = _post_json("/api/notes/ask", {"mode": "qa", "query": query, "doc_id": doc_ids[fname]})
            self.assertEqual(c, 200)
            self.assertTrue(qres["success"])
            ans = qres["message"]
            self.assertTrue(any(t in ans for t in expected_terms), f"{fname} QA missed {expected_terms} in: {ans}")

        # Verify Vision OCR indexed text inside the PNG
        c, ocr_res = _post_json("/api/notes/ask", {"mode": "qa", "query": "What code number appears in vision_tag.png?", "doc_id": doc_ids["vision_tag.png"]})
        self.assertEqual(c, 200)
        self.assertTrue("9042" in ocr_res["message"] or "AURA" in ocr_res["message"], f"OCR missed text: {ocr_res['message']}")

        # Verify end-to-end chat routing through /api/query hits Notes QA & Summary
        _, chat_qa = _post_json("/api/query", {"text": "according to my attached notes what is the firmware_version?"})
        self.assertEqual(chat_qa["intent"], "notes_qa")
        self.assertIn("4.7.2", chat_qa["message"])

        _, chat_sum = _post_json("/api/query", {"text": "summarize my attached pdf notes"})
        self.assertEqual(chat_sum["intent"], "notes_summary")
        self.assertTrue(chat_sum["success"])

        # Delete single doc & verify remaining count drops by 1
        c, del_res = _post_json("/api/notes/delete", {"id": doc_ids["orion_spec.txt"]})
        self.assertEqual(c, 200)
        self.assertNotIn("orion_spec.txt", {d["filename"] for d in del_res["documents"]})

        # Clear history purges all attached notes cleanly
        c, clr = _post_json("/api/history/clear", {})
        self.assertEqual(c, 200)
        self.assertTrue(clr["success"])
        _, after_docs = _get_json("/api/notes")
        self.assertEqual(after_docs["documents"], [])

        _, empty_qa = _post_json("/api/query", {"text": "what is in my notes?"})
        self.assertIn("Add Files", empty_qa["message"])


class TestStaticUIInvariantsAndCleanShutdown(unittest.TestCase):
    def test_protected_ui_invariants_present(self):
        html = (UI_DIR / "index.html").read_text(encoding="utf-8")
        css = (UI_DIR / "style.css").read_text(encoding="utf-8")
        app_js = (UI_DIR / "app.js").read_text(encoding="utf-8")
        reset_js = (UI_DIR / "reset_studio.js").read_text(encoding="utf-8")

        # Protected Header & Sidebar & Modal Invariants
        for needle in (
            'class="header-brand-divider"',
            'class="brand-heading-icon"',
            'src="aura-icon.png"',
            "No Internet Required",
            "100% Private &amp; On-Device",
            "Your Personal Assistant",
            'id="topPlaceholderCard"',
            'id="orbWrapper"',
            'id="voiceUnifiedControl"',
            'id="openNotesBrainBtn"',
            'id="themeToggleBtn"',
            'id="openNewsBtn"',
            'id="notesBrainModal"',
        ):
            self.assertIn(needle, html, f"Protected UI element missing: {needle}")

        # Control bar exact order inside .bottom-controls
        pos_voice = html.index('id="voiceUnifiedControl"')
        pos_notes = html.index('id="openNotesBrainBtn"')
        pos_theme = html.index('id="themeToggleBtn"')
        self.assertTrue(pos_voice < pos_notes < pos_theme, "Bottom control order violated")

        # Ensure removed clutter stayed removed
        for forbidden in ("notesQueryInput", "runNotesAction", "Calming Views", "Let's get a restart"):
            self.assertNotIn(forbidden, html, f"Removed UI element re-appeared: {forbidden}")
            self.assertNotIn(forbidden, reset_js, f"Removed UI element re-appeared in reset_studio.js: {forbidden}")

        # Progress bar remains hidden in CSS
        self.assertRegex(css, r"\.progress-bar-bg\s*\{[^}]*display:\s*none")

        # JS syntax validity via macOS JavaScriptCore if available
        jsc = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
        if jsc.is_file():
            for js_file, src in (("app.js", app_js), ("reset_studio.js", reset_js)):
                probe = f"try {{ new Function({json.dumps(src)}); }} catch(e) {{ print(e); quit(1); }}"
                res = subprocess.run([str(jsc), "-e", probe], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"JS syntax error in {js_file}: {res.stderr} {res.stdout}")

    def test_concurrency_and_offline_resilience_isolated(self):
        from aura_core.briefing import DailyBriefingService
        from aura_core.engine import AuraEngine
        from aura_core.handlers_mac import MacHandlers
        from aura_core.apps_mac import MacAppLauncher
        from aura_core.speech_mac import MacSpeechOutput
        from aura_core.web_service import WebService

        class FakeLLMAdapter:
            _is_ready = False
            def is_healthy(self): return False
            def start(self): return False
            def clear_history(self): pass
            def record_interaction(self, *a, **kw): pass
            def plan_agentic_actions(self, text): return ["check battery", "INVALID SQL"]
            def generate_chat_response(self, *a, **kw): return "Offline test response."

        with tempfile.TemporaryDirectory() as tmpdir:
            eng = AuraEngine(Path(tmpdir), MacAppLauncher, MacHandlers, MacSpeechOutput, llm=FakeLLMAdapter())
            try:
                # 1. Verify delayed command bound cleanly to TimerService cancels before firing
                fired = []
                orig_exec = eng._execute_delayed_action
                eng._execute_delayed_action = lambda a, s: fired.append(a)
                r = eng.handle_query("check battery in 2 seconds")
                self.assertTrue(r["success"])
                eng.timers.cancel_all()
                time.sleep(2.2)
                self.assertEqual(fired, [], "Cancelled delayed timer fired orphaned callback!")
                eng._execute_delayed_action = orig_exec

                # 2. Verify thread-safe SQLite & TimerService concurrency under burst workers
                errs: list[Exception] = []
                def worker(idx: int):
                    try:
                        res = eng.timers.create(60, label="Timer")
                        assert res.success
                        eng.handle_query("volume status")
                    except Exception as e:
                        errs.append(e)

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=5.0)
                self.assertEqual(errs, [], f"Concurrency errors: {errs}")
                eng.timers.cancel_all()

                # 3. Verify offline error handling on WebService & DailyBriefingService
                ws = WebService(eng.location)
                self.assertEqual(ws.extract_city("weather in NY"), "NY")
                import aura_core.briefing as br_mod
                orig_feeds = br_mod._FEEDS
                br_mod._FEEDS = (("Unreachable", "http://127.0.0.1:1/nonexistent.xml"),)
                try:
                    offline_news = DailyBriefingService(eng.db, eng.screentime, eng.pomodoros, eng.timers).get_top_news(force_refresh=True)
                    self.assertFalse(offline_news["success"])
                    self.assertTrue(offline_news.get("offline"))
                    self.assertEqual(offline_news["items"], [])
                    self.assertIn("offline", offline_news["error"].lower())
                    self.assertIn("network", offline_news["error"].lower())
                finally:
                    br_mod._FEEDS = orig_feeds
            finally:
                eng.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
