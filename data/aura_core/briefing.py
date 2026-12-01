from __future__ import annotations
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
import json
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET

from aura_core.net import http_get_bytes

log = logging.getLogger(__name__)

_NEWS_TTL_SECS = 600
_FEEDS = (
    ("Google News India", "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"),
    ("Google News", "https://news.google.com/rss?hl=en&gl=US&ceid=US:en"),
    ("BBC World", "https://feeds.bbci.co.uk/news/rss.xml"),
    ("NPR Top Stories", "https://feeds.npr.org/1001/rss.xml"),
)


def _format_duration(seconds: int) -> str:
    s = max(0, int(seconds or 0))
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h > 0:
        return f"{h}h {m}m"
    if m > 0:
        return f"{m}m"
    return f"{s}s"


def _format_hour_window(hour: int | None) -> str:
    if hour is None or not (0 <= hour <= 23):
        return "Collecting"
    start_dt = datetime.now().replace(hour=hour, minute=0)
    end_dt = datetime.now().replace(hour=(hour + 1) % 24, minute=0)
    return f"{start_dt.strftime('%I:%M %p')} – {end_dt.strftime('%I:%M %p')}"


def _clean_pub_time(pub_raw: str | None) -> str:
    if not pub_raw:
        return "Today"
    try:
        dt = parsedate_to_datetime(pub_raw.strip())
        local_dt = dt.astimezone()
        if local_dt.date() == datetime.now().date():
            return local_dt.strftime("Today · %I:%M %p")
        return local_dt.strftime("%b %d · %I:%M %p")
    except Exception:
        return "Today"


class DailyBriefingService:
    """Provides End-of-Day AI Focus Insights (SQLite + Qwen) and Live Top 5 Daily News (RSS)."""

    def __init__(self, db, screentime, pomodoros, timers):
        self.db = db
        self.screentime = screentime
        self.pomodoros = pomodoros
        self.timers = timers
        self._lock = threading.Lock()
        self._news_cache: dict | None = None
        self._news_ts: float = 0.0
        self._insights_cache: dict | None = None
        self._load_persisted_news()

    def _load_persisted_news(self):
        if self.db is None or not hasattr(self.db, "get_kv"):
            return
        raw = self.db.get_kv("daily_news")
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("items"):
                    self._news_cache = data
                    self._news_ts = 0.0  # stale by default so online fetch still refreshes when connected
            except Exception:
                pass

    def prefetch_async(self):
        """Quietly refreshes news cache on startup so offline runs show recent headlines."""
        threading.Thread(
            target=lambda: self.get_top_news(limit=5, force_refresh=True),
            name="AURA-News-Prefetch",
            daemon=True,
        ).start()

    def collect_today_metrics(self) -> dict:
        st = self.screentime.get_summary()
        active_secs = int(st.get("active_seconds", 0))
        idle_secs = int(st.get("idle_seconds", 0))
        switches = int(st.get("switches", 0))
        streak_secs = int(st.get("longest_streak_seconds", 0))
        top_apps = st.get("top_apps", [])
        peak_hour = st.get("peak_hour")
        peak_secs = int(st.get("peak_hour_seconds", 0))

        today_prefix = datetime.now().strftime("%Y-%m-%d")
        pomo_runs = 0
        routines_used = 0
        commands_today = 0
        timers_today = 0
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT intent, COUNT(*) AS cnt FROM activity_log WHERE timestamp LIKE ? GROUP BY intent",
                    (f"{today_prefix}%",),
                ).fetchall()
                for r in rows:
                    intent = (r["intent"] or "").lower()
                    cnt = int(r["cnt"] or 0)
                    commands_today += cnt
                    if "pomodoro" in intent and "cancel" not in intent:
                        pomo_runs += cnt
                    elif intent.startswith("routine_"):
                        routines_used += cnt
                    elif intent in ("set_timer", "set_alarm"):
                        timers_today += cnt
        except Exception:
            pass

        active_hours = active_secs / 3600.0
        switch_rate = round(switches / max(0.25, active_hours), 1) if active_secs >= 120 else switches

        if active_secs < 120:
            focus_grade = "Warming Up"
        elif streak_secs >= 1800 and switch_rate <= 45:
            focus_grade = "Deep Focus"
        elif switches > 80 and streak_secs < 900:
            focus_grade = "High Context-Switching"
        else:
            focus_grade = "Balanced Rhythm"

        return {
            "active_formatted": _format_duration(active_secs),
            "idle_formatted": _format_duration(idle_secs),
            "longest_streak_formatted": _format_duration(streak_secs),
            "switches": switches,
            "focus_grade": focus_grade,
            "peak_window": _format_hour_window(peak_hour) if peak_secs > 0 else "No peak yet",
            "top_apps": top_apps,
            "pomodoros_started": pomo_runs,
            "routines_started": routines_used,
            "timers_set": timers_today,
            "commands_today": commands_today,
            "generated_at": datetime.now().strftime("%I:%M %p"),
        }

    def generate_insights(self, llm_engine=None, force_refresh: bool = False) -> dict:
        with self._lock:
            if self._insights_cache and not force_refresh:
                # Update metrics live even if narrative is cached
                cached = dict(self._insights_cache)
                cached["metrics"] = self.collect_today_metrics()
                return cached

        metrics = self.collect_today_metrics()
        apps_text = ", ".join(
            f"{a['name']} ({_format_duration(a['seconds'])}, {a['pct']}%)"
            for a in metrics["top_apps"][:3]
        ) or "no dominant apps logged yet"

        ai_summary = None
        if llm_engine is not None and force_refresh:
            try:
                is_ready = getattr(llm_engine, "_is_ready", False) or (
                    hasattr(llm_engine, "is_healthy") and llm_engine.is_healthy()
                )
                if is_ready and hasattr(llm_engine, "_post_chat"):
                    prompt_facts = (
                        f"Today's Telemetry:\n"
                        f"- Active screen time: {metrics['active_formatted']} (Idle: {metrics['idle_formatted']})\n"
                        f"- Focus state: {metrics['focus_grade']}\n"
                        f"- Longest uninterrupted streak: {metrics['longest_streak_formatted']}\n"
                        f"- App switches: {metrics['switches']}\n"
                        f"- Peak focus window: {metrics['peak_window']}\n"
                        f"- Top apps: {apps_text}\n"
                        f"- Sessions started: {metrics['pomodoros_started']} Pomodoros, {metrics['routines_started']} routines, {metrics['timers_set']} timers\n"
                    )
                    payload = {
                        "model": "local-embedded",
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "You are AURA generating a concise End-of-Day Focus Reflection.\n"
                                    "Summarize the user's productivity in 2-3 clear sentences based STRICTLY on the exact numbers provided. "
                                    "Mention top apps, longest streak or peak hour, and 1 brief practical suggestion without inventing unstated reasons."
                                ),
                            },
                            {"role": "user", "content": prompt_facts},
                        ],
                        "temperature": 0.25,
                        "max_tokens": -1,
                    }
                    ai_summary = llm_engine._post_chat(payload, timeout=15.0)
            except Exception as exc:
                log.debug("Daily insight LLM skipped: %s", exc)

        if not ai_summary:
            if metrics["top_apps"]:
                ai_summary = (
                    f"Today you logged {metrics['active_formatted']} of active focus ({metrics['focus_grade']}), "
                    f"led by {apps_text}. Your longest unbroken streak reached {metrics['longest_streak_formatted']} "
                    f"across {metrics['switches']} app switches, peaking around {metrics['peak_window']}."
                )
            else:
                ai_summary = (
                    f"You have logged {metrics['active_formatted']} active time and {metrics['commands_today']} AURA actions today. "
                    "Keep AURA running while working to unlock your peak focus hour and app breakdown."
                )

        result = {
            "success": True,
            "summary": ai_summary,
            "metrics": metrics,
        }
        with self._lock:
            self._insights_cache = result
        return result

    def get_top_news(self, limit: int = 5, force_refresh: bool = False) -> dict:
        now_ts = time.monotonic()
        with self._lock:
            cached = self._news_cache
            if cached and not force_refresh and (now_ts - self._news_ts) < _NEWS_TTL_SECS:
                return cached

        for feed_label, feed_url in _FEEDS:
            try:
                xml_bytes = http_get_bytes(
                    feed_url,
                    headers={"User-Agent": "Mozilla/5.0 (Macintosh) AURA/2.0"},
                    timeout=6.0,
                )
                root = ET.fromstring(xml_bytes)
                raw_items = root.findall(".//item")
                parsed_items: list[dict] = []
                for idx, it in enumerate(raw_items[:limit], start=1):
                    raw_title = unescape((it.findtext("title") or "").strip())
                    if not raw_title:
                        continue
                    source_el = it.find("source")
                    source_name = unescape((source_el.text or "").strip()) if source_el is not None and source_el.text else ""
                    headline = raw_title
                    if not source_name and " - " in raw_title:
                        parts = raw_title.rsplit(" - ", 1)
                        if len(parts[1]) <= 40:
                            headline, source_name = parts[0].strip(), parts[1].strip()
                    elif source_name and headline.endswith(f" - {source_name}"):
                        headline = headline[: -(len(source_name) + 3)].strip()

                    headline = re.sub(r"\s+", " ", headline)
                    parsed_items.append({
                        "rank": idx,
                        "title": headline,
                        "source": source_name or feed_label,
                        "published": _clean_pub_time(it.findtext("pubDate")),
                        "link": (it.findtext("link") or "").strip(),
                    })

                if parsed_items:
                    spoken = "Here are today's top 5 news headlines. " + " ".join(
                        f"Number {item['rank']}: {item['title']}." for item in parsed_items
                    )
                    payload = {
                        "success": True,
                        "offline": False,
                        "feed_name": feed_label,
                        "updated_at": datetime.now().strftime("%I:%M %p"),
                        "items": parsed_items,
                        "spoken_summary": spoken,
                    }
                    with self._lock:
                        self._news_cache = payload
                        self._news_ts = now_ts
                    if self.db is not None and hasattr(self.db, "set_kv"):
                        self.db.set_kv("daily_news", json.dumps(payload, ensure_ascii=False), datetime.now().isoformat())
                    return payload
            except Exception as exc:
                log.debug("News feed %s failed: %s", feed_label, exc)

        # Explicitly report offline/disconnected network while still preserving any saved offline snapshot
        if cached and cached.get("items"):
            base_name = str(cached.get("feed_name") or "Saved Headlines").replace(" (Saved Offline)", "")
            spoken_saved = (
                "Your device is offline and the network is not connected. "
                "Here are your previously saved headlines. "
                + " ".join(f"Number {item['rank']}: {item['title']}." for item in cached["items"])
            )
            return {
                **cached,
                "success": True,
                "offline": True,
                "cached": True,
                "feed_name": f"{base_name} (Saved Offline)",
                "error": "Your device is offline — the network is not connected. Showing previously saved headlines below.",
                "spoken_summary": spoken_saved,
            }

        return {
            "success": False,
            "offline": True,
            "feed_name": "Device Offline · Network Not Connected",
            "updated_at": datetime.now().strftime("%I:%M %p"),
            "items": [],
            "error": "Your device is offline — the network is not connected. Connect to Wi-Fi and click Refresh to fetch the latest daily news.",
            "spoken_summary": "Your device is offline and the network is not connected. Please connect to Wi-Fi and click Refresh to fetch the latest daily news.",
        }
