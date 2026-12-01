from __future__ import annotations
from html import unescape
import json
import logging
import re
import urllib.parse
import xml.etree.ElementTree as ET

from aura_core.net import http_get_bytes

log = logging.getLogger(__name__)

_SHORT_CITY_ALLOW = frozenset({"ny", "la", "sf", "dc", "uk", "uae"})
_NON_CITY_2CHAR = frozenset({"is", "to", "it", "me", "up", "be", "so", "do", "go", "no", "am", "an", "as", "at", "by", "he", "if", "in", "my", "of", "on", "or", "us", "we"})


class WebService:
    """Provides headless live web search and real-time weather information directly in chat."""

    def __init__(self, location_service=None):
        self.location_service = location_service
        self._user_agent = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

    def parse_weather_query(self, query: str, default_city: str = "Chennai") -> tuple[str, str]:
        """
        Parses a natural language weather query into (target_city, time_scope).
        time_scope can be 'current', 'today', 'tomorrow', 'day_after_tomorrow'.
        """
        lowered = query.lower().strip().rstrip("?.! ")

        # 1. Detect time scope
        time_scope = "current"
        if re.search(r"\b(?:day\s+after\s+tomorrow|in\s+2\s+days|two\s+days\s+from\s+now)\b", lowered):
            time_scope = "day_after_tomorrow"
        elif re.search(r"\b(?:tomorrow|tmrw|next\s+day)\b", lowered):
            time_scope = "tomorrow"
        elif re.search(r"\b(?:today|tonight|this\s+evening|this\s+afternoon|this\s+morning|right\s+now|currently|now)\b", lowered):
            time_scope = "today"

        # 2. Extract city:
        # Strip common weather introductory / action phrases
        cleaned = re.sub(
            r"\b(?:what(?:'s|\s+is)?(?:\s+the)?|how(?:'s|\s+is)?(?:\s+the)?|tell\s+me(?:\s+about)?(?:\s+the)?|"
            r"check(?:\s+the)?|show(?:\s+me)?(?:\s+the)?|give\s+me(?:\s+the)?|will\s+it\s+rain|is\s+it\s+raining|"
            r"is\s+it\s+going\s+to\s+rain|temperature|forecast|climate|weather|conditions?)\b",
            " ",
            lowered,
        )

        # Strip all time expressions so they never get misclassified as a city name
        cleaned = re.sub(
            r"\b(?:day\s+after\s+tomorrow|tomorrow|tmrw|next\s+day|today|tonight|right\s+now|currently|now|"
            r"this\s+morning|this\s+afternoon|this\s+evening|this\s+weekend|weekly|daily)\b",
            " ",
            cleaned,
        )

        # Strip spatial/local indicators
        cleaned = re.sub(
            r"\b(?:here|there|around\s+here|near\s+me|my\s+area|my\s+city|my\s+location|current\s+location|"
            r"this\s+place|locally|local|outside)\b",
            " ",
            cleaned,
        )

        # Strip dangling prepositions & articles
        cleaned = re.sub(r"\b(?:in|for|at|of|like|around|near|the|a|an)\b", " ", cleaned)
        candidate = re.sub(r"\s+", " ", cleaned).strip()

        city = ""
        if candidate and not candidate.isdigit():
            c_low = candidate.lower()
            if len(candidate) > 2 or c_low in _SHORT_CITY_ALLOW or (len(candidate) == 2 and c_low not in _NON_CITY_2CHAR):
                city = candidate.upper() if len(candidate) == 2 else candidate.title()

        # If no explicit city remains, resolve from active location service
        if not city:
            if self.location_service:
                try:
                    loc = self.location_service.get_location()
                    if loc and loc.get("city"):
                        city = loc["city"]
                except Exception:
                    pass
        if not city:
            city = default_city

        return city, time_scope

    def extract_city(self, text: str, default_city: str = "Chennai") -> str:
        """Extracts city target from a weather query (backward compatible)."""
        city, _ = self.parse_weather_query(text, default_city)
        return city

    def get_live_weather(self, query: str) -> str:
        """Fetches live meteorological weather or forecast for the requested or current city."""
        city, scope = self.parse_weather_query(query)
        try:
            url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1"
            data = json.loads(http_get_bytes(url, headers={"User-Agent": "curl/7.68.0"}, timeout=5.0).decode("utf-8"))

            # 1. Tomorrow Forecast
            if scope == "tomorrow" and len(data.get("weather", [])) > 1:
                w = data["weather"][1]
                maxtemp = w.get("maxtempC", "")
                mintemp = w.get("mintempC", "")
                hourly = w.get("hourly", [])
                midday = hourly[4] if len(hourly) > 4 else (hourly[0] if hourly else {})
                desc = midday.get("weatherDesc", [{}])[0].get("value", "").strip() or "Partly cloudy"
                chance_rain = midday.get("chanceofrain", "0")
                humidity = midday.get("humidity", "")
                wind = midday.get("windspeedKmph", "")

                rain_clause = f", {chance_rain}% chance of rain" if chance_rain and chance_rain != "0" else ""
                humidity_clause = f", {humidity}% humidity" if humidity else ""
                wind_clause = f", wind at {wind} km/h" if wind else ""
                return (
                    f"Tomorrow's forecast for {city} is {desc} with a high of {maxtemp}°C and a low of {mintemp}°C"
                    f"{rain_clause}{humidity_clause}{wind_clause}."
                )

            # 2. Day After Tomorrow Forecast
            if scope == "day_after_tomorrow" and len(data.get("weather", [])) > 2:
                w = data["weather"][2]
                date = w.get("date", "")
                maxtemp = w.get("maxtempC", "")
                mintemp = w.get("mintempC", "")
                hourly = w.get("hourly", [])
                midday = hourly[4] if len(hourly) > 4 else (hourly[0] if hourly else {})
                desc = midday.get("weatherDesc", [{}])[0].get("value", "").strip() or "Partly cloudy"
                chance_rain = midday.get("chanceofrain", "0")

                rain_clause = f" with a {chance_rain}% chance of rain" if chance_rain and chance_rain != "0" else ""
                return (
                    f"The forecast for {city} on {date} (day after tomorrow) is {desc} with a high of {maxtemp}°C "
                    f"and a low of {mintemp}°C{rain_clause}."
                )

            # 3. Current / Today Weather
            cur = data["current_condition"][0]
            temp = cur["temp_C"]
            feels = cur["FeelsLikeC"]
            desc = cur["weatherDesc"][0]["value"].strip()
            humidity = cur["humidity"]
            wind = cur["windspeedKmph"]

            today_w = data["weather"][0] if data.get("weather") else {}
            maxtemp = today_w.get("maxtempC", "")
            mintemp = today_w.get("mintempC", "")
            high_low = f" (Today's high: {maxtemp}°C, low: {mintemp}°C)" if maxtemp and mintemp else ""

            return (
                f"The current weather in {city} is {temp}°C ({desc}) with a feels-like temperature of "
                f"{feels}°C, {humidity}% humidity, and wind at {wind} km/h{high_low}."
            )
        except Exception as exc:
            log.warning("Live weather fetch failed for %s: %s", city, exc)
            target = f"tomorrow's weather forecast for {city}" if scope == "tomorrow" else f"live weather for {city}"
            return f"Unable to fetch {target} right now. Please check your network connection."

    def search_live_snippets(self, query: str, max_results: int = 5) -> list[str]:
        """Fetches headless real-time snippets via DuckDuckGo IA, Wikipedia MediaWiki API, and Google News RSS."""
        clean_q = re.sub(
            r"^(?:find\s+out|search\s+for|search\s+web\s+for|search\s+the\s+web\s+for|look\s+up|tell\s+me|check)\s+",
            "",
            query,
            flags=re.IGNORECASE,
        ).strip().rstrip("?.! ")
        if not clean_q:
            return []

        snippets: list[str] = []

        # 1. DuckDuckGo Instant Answer API (fast structured facts)
        try:
            api_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(clean_q)}&format=json&no_html=1&skip_disambig=1"
            data = json.loads(http_get_bytes(api_url, headers={"User-Agent": "AURA-Desktop-Assistant/2.0"}, timeout=4.0).decode("utf-8"))
            abstract = (data.get("AbstractText") or "").strip()
            if abstract:
                snippets.append(abstract)
            for topic in data.get("RelatedTopics", [])[:3]:
                if isinstance(topic, dict) and topic.get("Text"):
                    snippets.append(topic["Text"].strip())
        except Exception as exc:
            log.debug("DuckDuckGo API lookup failed: %s", exc)

        # 2. Wikipedia Search + Intro Extracts (with descriptive User-Agent)
        if len(snippets) < max_results:
            wiki_query = re.sub(r"\b(?:who\s+is(?:\s+the)?|what\s+is(?:\s+the)?|current|latest)\b", " ", clean_q, flags=re.IGNORECASE)
            wiki_query = re.sub(r"\s+", " ", wiki_query).strip() or clean_q
            try:
                w_url = (
                    "https://en.wikipedia.org/w/api.php?action=query&generator=search"
                    f"&gsrsearch={urllib.parse.quote(wiki_query)}&gsrlimit=2"
                    "&prop=extracts&exintro=1&explaintext=1&exsentences=4&format=json"
                )
                pages = json.loads(
                    http_get_bytes(
                        w_url,
                        headers={"User-Agent": "AURA-Desktop-Assistant/2.0 (VIT Chennai MDP; local-offline-assistant)"},
                        timeout=5.0,
                    ).decode("utf-8")
                ).get("query", {}).get("pages", {})
                for page in pages.values():
                    ext = (page.get("extract") or "").strip()
                    title = (page.get("title") or "").strip()
                    if ext:
                        snippets.append(f"{title}: {ext}")
            except Exception as exc:
                log.debug("Wikipedia API lookup failed: %s", exc)

        # 3. Google News RSS Search (for recent / breaking events & current topics)
        if len(snippets) < max_results:
            try:
                gn_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(clean_q)}&hl=en&gl=US&ceid=US:en"
                root = ET.fromstring(http_get_bytes(gn_url, headers={"User-Agent": self._user_agent}, timeout=5.0))
                for it in root.findall(".//item")[:max_results]:
                    t = unescape((it.findtext("title") or "").strip())
                    pub = (it.findtext("pubDate") or "").strip()
                    if t:
                        snippets.append(f"{t} ({pub[:16]})" if pub else t)
            except Exception as exc:
                log.debug("Google News RSS search failed: %s", exc)

        return snippets[:max_results]

    def is_live_web_query(self, text: str) -> bool:
        """Determines if a query specifically asks for live web lookups or real-time info."""
        lowered = text.lower().strip()
        live_triggers = (
            "find out", "search web", "search the web", "look up", "browse web",
            "latest", "current", "recent", "who is the new", "who is the current", "who is the latest",
            "vice chancellor", "prime minister", "president of", "ceo of",
            "who won", "score of", "match today", "stock price", "price of",
            "today's news", "latest news", "breaking news",
            "nirf", "ranking of", "highest rating", "top institute", "top college", "highest ranking"
        )
        return any(trig in lowered for trig in live_triggers)

    def answer_with_live_web(self, query: str, llm_engine) -> str | None:
        """Fetches live web snippets and synthesizes an accurate answer via local Qwen LLM."""
        snippets = self.search_live_snippets(query)
        if not snippets:
            return None

        context_text = "\n".join(f"• {s}" for s in snippets)
        messages = [
            {
                "role": "system",
                "content": (
                    "You are A.U.R.A. 2.0 with real-time web access.\n"
                    "Answer the user question concisely and factually (1-3 sentences) using ONLY the live web search context below.\n"
                    "Never say you lack internet or real-time access. State the facts directly.\n\n"
                    f"Live Web Search Results:\n{context_text}"
                ),
            },
            {"role": "user", "content": query},
        ]
        payload = {
            "model": "local-embedded",
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": -1,
        }
        try:
            reply = llm_engine._post_chat(payload, timeout=20.0)
            if reply:
                return reply
        except Exception as exc:
            log.warning("Live web LLM answer generation failed: %s", exc)

        return f"Based on live search results: {snippets[0]}"
