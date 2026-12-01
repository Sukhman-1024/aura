from __future__ import annotations
from datetime import datetime, timedelta
import logging
from pathlib import Path
import re
import subprocess
import threading
from typing import Any
from zoneinfo import ZoneInfo

from aura_core.briefing import DailyBriefingService
from aura_core.db import Database
from aura_core.knowledge_base import KnowledgeBase
from aura_core.llm_engine import EmbeddedLLMEngine
from aura_core.location import LocationService
from aura_core.reminders import ReminderService
from aura_core.routines import RoutineManager
from aura_core.screentime import ScreenTimeService
from aura_core.stt_mac import MacSpeechRecognizer
from aura_core.timers import PomodoroService, TimerService
from aura_core.web_service import WebService

log = logging.getLogger(__name__)

# Pre-compiled high-frequency regex patterns (zero per-query regex compile overhead)
_GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|greetings|good\s+(?:morning|afternoon|evening|night|day))(?:\s+aura|\s+there|\s+assistant)?[.!?\s]*$",
    re.IGNORECASE,
)
_INFO_Q_RE = re.compile(r"^(?:what|why|how|who|when|where|which)\b")
_INFO_PHRASES = (
    "explain", "describe", "define", "tell me a", "tell me about", "tell me something",
    "give me a", "can you explain", "could you explain", "do you know", "write a", "write me", "joke",
    "how to ", "how do i ", "how can i ", "how does ", "why does ", "why is ",
)

_PREFIX_NORM_RE = re.compile(
    r"^(?:"
    r"(?:hi|hello|hey|greetings|good\s+(?:morning|afternoon|evening|day))(?:\s+aura|\s+assistant)?[,.\s!?]*|"
    r"(?:aura|assistant)[,.\s!?]+|"
    r"(?:can|could|would)\s+(?:you|u)\s+(?:please\s+)?(?:mind\s+)?|"
    r"please\s+|"
    r"i\s+(?:really\s+)?(?:want|need|wish)\s+(?:(?:you|u)\s+to\s+|to\s+)|"
    r"i(?:'d|\s+would)\s+(?:really\s+)?(?:like|appreciate\s+it\s+if)\s+(?:(?:you|u)\s+to\s+|(?:you|u)\s+could\s+|to\s+)|"
    r"go\s+ahead\s+and\s+|kindly\s+|help\s+me\s+(?:to\s+)?|just\s+|now\s+"
    r")+",
    re.IGNORECASE,
)
_SUFFIX_NORM_RE = re.compile(
    r"(?:[\s,]+(?:for\s+me|right\s+now|asap|(?<!from\s)now|please|if\s+possible|if\s+(?:you|u)\s+can|quickly|thanks|thank\s+you))+$",
    re.IGNORECASE,
)
_TYPO_OFF_RE1 = re.compile(r"\b(turn|switch|shut)\s+(it|bluetooth|wi-?fi|wifi)\s+of\b", re.IGNORECASE)
_TYPO_OFF_RE2 = re.compile(r"\b(turn|switch)\s+of\s+(bluetooth|wi-?fi|wifi)\b", re.IGNORECASE)
_APP_DESC_RE1 = re.compile(r"\b(?:the\s+)?(?:app|application|program|software)\s+(?:named|called)\s+", re.IGNORECASE)
_APP_DESC_RE2 = re.compile(r"\b(?:the\s+)?(?:app|application|program)\s+([a-zA-Z0-9_.\-]+)\b", re.IGNORECASE)
_APP_DESC_RE3 = re.compile(r"\b([a-zA-Z0-9_.\-]+)\s+(?:app|application)\b", re.IGNORECASE)

_GERUND_RE = re.compile(r"^(open|launch|clos|quitt|sett|tak|mut|unmut|reopen)ing\b", re.IGNORECASE)
_GERUND_MAP = {
    "open": "open", "launch": "launch", "clos": "close", "quitt": "quit",
    "sett": "set", "tak": "take", "mut": "mute", "unmut": "unmute", "reopen": "reopen",
}

_CMD_PATTERNS = (
    re.compile(r"^(?:open|launch|start|run)\s+(?!(?:what|how|why|who|when|where|a\s+timer|timer)\b)[a-zA-Z0-9_.\-\s]+$"),
    re.compile(r"^(?:close|quit|exit|kill|stop|shut\s+down|terminate)\s+(?!(?:what|how|why|who|when|where)\b)[a-zA-Z0-9_.\-\s]+$"),
    re.compile(r"^(?:reopen|open\s+again|open\s+it\s+again|reopen\s+it|launch\s+again)$"),
    re.compile(r"^(?:set|start|create|add)\s+(?:a\s+)?timer\s+(?:for|of|to)\s+\d+\s*(?:sec|second|min|minute|hr|hour|s|m|h)s?$"),
    re.compile(r"^(?:set|start|create)\s+(?:a\s+)?\d+\s*(?:sec|second|min|minute|hr|hour|s|m|h)s?\s+timer$"),
    re.compile(r"^set\s+(?:an?\s+)?alarm\s+(?:for|at)\s+.+$"),
    re.compile(r"^remind\s+me\s+(?:to\s+)?.+\s+(?:in|at)\s+.+$"),
    re.compile(r"^(?:mute|unmute|take\s+(?:a\s+)?screenshot|empty\s+(?:the\s+)?(?:trash|recycle\s+bin)|lock\s+screen|sleep|volume\s+up|volume\s+down)$"),
    re.compile(r"^(?:check\s+(?:my\s+|the\s+)?)?(?:battery|wi-?fi|wifi|bluetooth|volume)(?:\s+(?:status|level))?$"),
    re.compile(r"^set\s+volume\s+(?:to\s+)?\d+\s*%?$"),
    re.compile(r"^(?:turn\s+(?:on|off)|enable|disable|activate|toggle|check)\s+(?:bluetooth|wi-?fi|wifi|dark\s+mode|light\s+mode)$"),
    re.compile(r"^(?:switch\s+(?:to\s+)?|use\s+)?(?:dark|light)\s+mode$"),
    re.compile(r"^(?:bluetooth|wi-?fi|wifi)\s+(?:on|off|status)$"),
    re.compile(r"^(?:turn|switch)\s+it\s+(?:on|off)$"),
    re.compile(r"^(?:start|begin|stop|cancel)\s+(?:study|coding)\s+mode$"),
    re.compile(r"^(?:start|stop|cancel)\s+(?:a\s+)?(?:pomodoro|focus\s+session|timer|timers)$"),
    re.compile(r"^(?:play|pause|resume|toggle)\s+(?:spotify|music|media|song)$"),
    re.compile(r"^(?:next|previous|skip)\s+(?:track|song)$"),
    re.compile(r"^(?:open|go\s+to)\s+(?:my\s+)?(?:documents|downloads|desktop|home|pictures|music)\s*(?:folder)?$"),
    re.compile(r"^(?:search|google)\s+(?:for\s+)?.+$"),
)

_ACTION_HINT_RE = re.compile(
    r"\b(?:open|launch|start|close|quit|exit|stop|mute|unmute|volume|timer|alarm|remind|wifi|wi-?fi|bluetooth|sleep|lock|screenshot|trash|mode|pomodoro|focus|spotify|music|youtube|search|google|reopen)\b",
    re.IGNORECASE,
)
_REALTIME_LIMIT_PHRASES = (
    "don't have real-time", "do not have real-time", "no real-time access",
    "cannot browse the internet", "don't have internet access", "offline model",
    "not able to access real-time", "check the official website",
)
_KNOWN_WEB_TARGETS = {
    "research gate": ("ResearchGate", "https://www.researchgate.net"),
    "researchgate": ("ResearchGate", "https://www.researchgate.net"),
    "searchgate": ("ResearchGate", "https://www.researchgate.net"),
    "search gate": ("ResearchGate", "https://www.researchgate.net"),
    "scopus": ("Scopus", "https://www.scopus.com"),
    "google scholar": ("Google Scholar", "https://scholar.google.com"),
    "scholar": ("Google Scholar", "https://scholar.google.com"),
    "arxiv": ("arXiv", "https://arxiv.org"),
    "ieee": ("IEEE Xplore", "https://ieeexplore.ieee.org"),
    "ieee xplore": ("IEEE Xplore", "https://ieeexplore.ieee.org"),
    "pubmed": ("PubMed", "https://pubmed.ncbi.nlm.nih.gov"),
    "canva": ("Canva", "https://www.canva.com"),
    "youtube music": ("YouTube Music", "https://music.youtube.com"),
    "github": ("GitHub", "https://github.com"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com"),
    "reddit": ("Reddit", "https://www.reddit.com"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org"),
    "netflix": ("Netflix", "https://netflix.com"),
    "twitter": ("X (Twitter)", "https://x.com"),
    "x": ("X", "https://x.com"),
    "stackoverflow": ("Stack Overflow", "https://stackoverflow.com"),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com"),
    "gmail": ("Gmail", "https://mail.google.com"),
    "google": ("Google", "https://www.google.com"),
    "amazon": ("Amazon", "https://www.amazon.com"),
}
_QUICK_SHORTCUT_RE = re.compile(
    r"^(?:open|launch|go\s+to)\s+(github|chatgpt|google|gmail|twitter|x|reddit|netflix|linkedin|wikipedia|amazon|maps)\b"
)
_CONTEXT_PRONOUNS = frozenset(("it", "again", "it again", "that", "that again", "this", "this again", "app", "the app", "reopen", "reopen it"))

# Pre-compiled NLU & query patterns (direct C _sre dispatch without per-call cache lookup)
_LAST_APP_MSG_RE = re.compile(r"(?:Opening|Closed|Restarting)\s+([a-zA-Z0-9_.\-\s]+)\.?")
_STT_NIRF_RE = re.compile(r"\b(?:nerve|niraf|nerf|nafe|nyrf)\s+(?:rating|ranking|rankings|score|scores|framework|board)\b", re.IGNORECASE)
_STT_RG_RE = re.compile(r"\b(?:reseach\s*gate|research\s+gate)\b", re.IGNORECASE)
_STT_SCOPUS_RE = re.compile(r"\b(?:scope\s*us|scopas)\b", re.IGNORECASE)
_STT_FILLER_RE = re.compile(r"^(?:uh+|um+|er+|ah+)[,.\s]+", re.IGNORECASE)
_DELAY_M1_RE = re.compile(r"^(.*?)\s+(?:in|at|after)\s+(\d+)\s*(s|sec|second|m|min|minute|h|hr|hour)s?(?:\s+from\s+now)?$", re.IGNORECASE)
_DELAY_M2_RE = re.compile(r"^(?:in|at|after)\s+(\d+)\s*(s|sec|second|m|min|minute|h|hr|hour)s?(?:\s+from\s+now)?[,\s]+(.*?)$", re.IGNORECASE)

_TIME_Q_RE = re.compile(r"\b(?:what\s+is\s+)?(?:the\s+)?(?:current\s+)?time(?:\s+is\s+it|\s+right\s+now|\s+now)?(?:\s+in\s+([a-zA-Z\s]+))?\b")
_CITY_TIMEZONES = {
    "london": "Europe/London",
    "uk": "Europe/London",
    "new york": "America/New_York",
    "ny": "America/New_York",
    "nyc": "America/New_York",
    "los angeles": "America/Los_Angeles",
    "la": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles",
    "sf": "America/Los_Angeles",
    "chicago": "America/Chicago",
    "toronto": "America/Toronto",
    "paris": "Europe/Paris",
    "berlin": "Europe/Berlin",
    "dubai": "Asia/Dubai",
    "singapore": "Asia/Singapore",
    "tokyo": "Asia/Tokyo",
    "seoul": "Asia/Seoul",
    "beijing": "Asia/Shanghai",
    "shanghai": "Asia/Shanghai",
    "hong kong": "Asia/Hong_Kong",
    "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne",
    "moscow": "Europe/Moscow",
    "chennai": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata",
    "delhi": "Asia/Kolkata",
    "new delhi": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata",
    "bengaluru": "Asia/Kolkata",
    "kolkata": "Asia/Kolkata",
    "india": "Asia/Kolkata",
}
_SCREEN_TIME_RE = re.compile(
    r"\b(?:screen\s*time|app\s+usage|how\s+long\s+have\s+i\s+(?:been|used|spent)|which\s+apps?\s+did\s+i\s+use|most\s+used\s+apps?|today'?s\s+usage)\b"
)
_DATE_Q_RE = re.compile(r"\b(what\s+is\s+)?(today('?s)?\s+date|the\s+date\s+today|date\s+today|what\s+date\s+is\s+it)\b")
_DAY_Q_RE = re.compile(r"\b(what\s+day\s+is\s+it|what\s+day\s+of\s+the\s+week)\b")
_LOC_SET_RE1 = re.compile(r"\b(?:set|change|update)\s+(?:my\s+)?location\s+to\s+([a-zA-Z\s]+)")
_LOC_SET_RE2 = re.compile(r"^(?:my\s+location\s+is|i\s+am\s+in)\s+([a-zA-Z\s]+)")
_LOC_Q_RE = re.compile(r"\b(where\s+am\s+i|where\s+i\s+am|what(?:'?s|\s+is)?(?:\s+my)?(?:\s+(?:exact|current))?\s+location|current\s+location|(?:my|exact)\s+location|what\s+city\s+am\s+i\s+in|where\s+do\s+i\s+live)\b")
_ALARM_RE = re.compile(r"(?:set\s+(?:an?\s+)?alarm\s+(?:for|at)\s+|wake\s+me\s+up\s+at\s+|alarm\s+(?:for|at)\s+)(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?")
_REL_REM_RE = re.compile(r"remind\s+me\s+(?:to\s+)?(.+?)\s+in\s+(\d+)\s*(min|minute|hour|sec|second)s?")
_ABS_REM_RE = re.compile(r"remind\s+me\s+(?:to\s+)?(.+?)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?")
_TRASH_RE = re.compile(r"\b(empty|clear|clean)\s+(the\s+)?(recycle\s*bin|trash|bin)\b")
_SCREENSHOT_RE = re.compile(r"\b(take\s+(a\s+)?screenshot|capture\s+(the\s+)?screen|screenshot)\b")
_BATTERY_RE = re.compile(
    r"\b(?:check|what(?:'?s|\s+is)|how\s+much|show|tell\s+me)\s+(?:my\s+|the\s+)?battery\b|"
    r"\bbattery\s+(?:status|percentage|level|%)\b|"
    r"^(?:my\s+)?battery$",
    re.IGNORECASE,
)
_LOCK_RE = re.compile(r"\b(lock\s+(the\s+)?(screen|workstation|pc|computer)|lock\s+screen)\b")
_SLEEP_RE = re.compile(r"\b(put\s+(computer|pc)\s+to\s+sleep|sleep\s+computer|sleep\s+pc)\b")
_BT_ON_RE = re.compile(r"\b(?:turn\s+on|enable|activate|switch\s+on|start)\s+bluetooth\b|\bbluetooth\s+(?:on|enable|activate)\b")
_BT_OFF_RE = re.compile(r"\b(?:turn\s+off|turn\s+of|disable|deactivate|switch\s+off|switch\s+of|stop)\s+bluetooth\b|\bbluetooth\s+(?:off|of|disable|deactivate)\b")
_BT_TOGGLE_RE = re.compile(r"\b(?:toggle|switch)\s+bluetooth\b")
_BT_STATUS_RE = re.compile(r"\b(?:check|status\s+of|is|what\s+is\s+the\s+status\s+of)\s+bluetooth\b|\bbluetooth\s+status\b|\bis\s+bluetooth\s+(?:on|off|running)\b")
_WIFI_ON_RE = re.compile(r"\b(?:turn\s+on|enable|activate|switch\s+on|start)\s+(?:wi-?fi|wifi|internet|network)\b")
_WIFI_OFF_RE = re.compile(r"\b(?:turn\s+off|turn\s+of|disable|deactivate|switch\s+off|switch\s+of|stop)\s+(?:wi-?fi|wifi|internet|network)\b")
_WIFI_STATUS_RE = re.compile(r"\b(?:check|status\s+of|is|what\s+is\s+the\s+status\s+of)\s+(?:wi-?fi|wifi)\b|\b(?:wi-?fi|wifi)\s+status\b")
_CTX_BT_NOT_OFF_RE = re.compile(r"\b(?:it'?s|it\s+is|it)?\s*(?:still|not|didn'?t)\s*(?:off|turn\s+off|shut\s+off|disabled)\b")
_CTX_BT_NOT_ON_RE = re.compile(r"\b(?:it'?s|it\s+is|it)?\s*(?:still|not|didn'?t)\s*(?:on|turn\s+on|enabled)\b")
_CTX_IT_OFF_RE = re.compile(r"\b(?:turn|switch)\s+it\s+(?:off|of)\b")
_CTX_IT_ON_RE = re.compile(r"\b(?:turn|switch)\s+it\s+on\b")
_CTX_IT_TOGGLE_RE = re.compile(r"\btoggle\s+it\b")
_THEME_CHECK_RE = re.compile(
    r"\b(?:(?:check|detect|tell\s+me|which)\s+(?:whether\s+(?:i\s+am|i'?m|mac|system|it)\s+(?:is\s+)?in\s+)?(?:(?:my|the|current|system)\s+)?(?:dark\s*(?:mode|theme)|light\s*(?:mode|theme)|appearance|color\s*(?:mode|scheme)|theme)|"
    r"what(?:'?s|\s+is)\s+(?:my|the|current|system)\s+(?:appearance|color\s*(?:mode|scheme)|theme|mode)|"
    r"(?:am\s+i|are\s+we|is\s+(?:my\s+)?(?:mac|laptop|system|it))\s+in\s+(?:dark|light)\s*(?:mode|theme)?(?:\s+or\s+(?:dark|light)\s*(?:mode|theme)?)?|"
    r"what\s+(?:mode|theme)\s+(?:am\s+i|is\s+(?:my\s+)?(?:mac|system))\s+(?:in|using)|"
    r"(?:check|match|sync|auto\s*(?:adjust|detect|sync)|automatically\s+adjust)\s+(?:my\s+|the\s+)?(?:dark\s*/?\s*light|light\s*/?\s*dark|theme|appearance|colors?|colour))\b|"
    r"\bwhether\b.*\b(?:dark|light)\s+(?:mode|theme)\b",
    re.IGNORECASE,
)
_THEME_DARK_RE = re.compile(
    r"\b(?:switch\s+to|turn\s+on|enable|set(?:\s+theme)?\s+to|change\s+(?:to|theme\s+to)|use|apply|go)\s+(?:dark|black)\s*(?:mode|theme|colour|color)?\b|"
    r"\b(?:turn|switch)\s+off\s+light\s*(?:mode|theme)\b|^(?:dark|black)\s+(?:mode|theme)$",
    re.IGNORECASE,
)
_THEME_LIGHT_RE = re.compile(
    r"\b(?:switch\s+to|turn\s+on|enable|set(?:\s+theme)?\s+to|change\s+(?:to|theme\s+to)|use|apply|go)\s+(?:light|white)\s*(?:mode|theme|colour|color)?\b|"
    r"\b(?:turn|switch)\s+off\s+dark\s*(?:mode|theme)\b|^(?:light|white)\s+(?:mode|theme)$",
    re.IGNORECASE,
)
_WEATHER_RE = re.compile(
    r"\b(?:weather|forecast|temperature|will\s+it\s+rain|is\s+it\s+raining|is\s+it\s+going\s+to\s+rain)\b",
    re.IGNORECASE,
)
_YT_Q_RE1 = re.compile(r"^(?:open|play|search|show|find)\s+(.+?)\s+(?:on|in)\s+youtube\b", re.IGNORECASE)
_YT_Q_RE2 = re.compile(r"^(?:search\s+youtube\s+for|youtube\s+search\s+for)\s+(.+)$", re.IGNORECASE)
_YT_MUSIC_RE = re.compile(r"\byoutube\s+music\b")
_YT_OPEN_RE = re.compile(r"^(?:open|launch|go\s+to)\s+youtube\b")
_STOP_MODE_RE = re.compile(r"^(?:end|stop|cancel|exit|quit)(?:\s+(?:the\s+)?(?:routine|mode|session))?$")
_STUDY_OFF_RE = re.compile(r"\b(cancel|end|stop|exit|disable|turn\s*off)\s*study\s*mode\b")
_STUDY_ON_RE = re.compile(r"\b(activate|start|enable|enter|run|open)?\s*study\s*mode\b")
_CODING_OFF_RE = re.compile(r"\b(cancel|end|stop|exit|disable|turn\s*off)\s*coding\s*mode\b")
_CODING_ON_RE = re.compile(r"\b(activate|start|enable|enter|run|open)?\s*coding\s*mode\b")
_POMO_START_RE1 = re.compile(r"\b(?:start|begin)\s+(?:a\s+)?(?:(\d+)\s*(?:min|minute|m)?\s+)?(?:pomodoro|focus(?:\s+session)?)\b")
_POMO_START_RE2 = re.compile(r"\b(?:start|begin)\s+(?:a\s+)?(?:pomodoro|focus(?:\s+session)?)(?:\s+(?:for|of)\s+(\d+)\s*(?:min|minute|m)?)?\b")
_POMO_STOP_RE = re.compile(r"\b(cancel|stop|end)\s+(the\s+)?(pomodoro|focus(?:\s+session)?)\b")
_TIMERS_CLEAR_RE = re.compile(r"\b(clear\s+all|delete\s+all|cancel\s+all)\s+timers?\b")
_TIMER_CANCEL_RE = re.compile(r"\b(cancel|stop|delete|close|clear)\s+(?:the\s+|active\s+)?timer\b")
_TIMER_SET_RE = re.compile(
    r"\b(?:set|start|create|add)\s+(?:a\s+)?timer\s+(?:for|of|to)\s+(\d+)\s*(min|minute|sec|second|hour|hr)s?\b|"
    r"\b(?:set|start|create)\s+(?:a\s+)?(\d+)\s*(min|minute|sec|second|hour|hr)s?\s+timer\b"
)
_VOL_STATUS_RE = re.compile(r"^(?:volume\s+status|check\s+volume|what(?:'?s|\s+is)\s+(?:the\s+|my\s+)?(?:current\s+)?volume)\b", re.IGNORECASE)
_VOL_SET_RE = re.compile(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d+)(?:%)?\b")
_MUTE_RE = re.compile(r"^(?:mute|unmute|silence)(?:\s+(?:the\s+)?(?:audio|sound|volume))?$|^(?:toggle\s+mute)$")
_MEDIA_PLAY_RE = re.compile(r"\b(play|toggle|pause|resume)\s+(spotify|music|media|song)\b")
_MEDIA_NEXT_RE = re.compile(r"\b(next\s+track|next\s+song|skip\s+song|skip\s+track)\b")
_MEDIA_PREV_RE = re.compile(r"\b(previous\s+track|previous\s+song|last\s+song)\b")
_SEARCH_RE = re.compile(
    r"^(?:search\s+(?:google|web|chrome)\s+(?:for\s+)?(.+)|search\s+(?:for\s+)?(.+?)\s+on\s+(?:chrome|google|the\s+web|safari|browser)|search\s+(?:for\s+)?(.+)|google\s+(?:search\s+for\s+|for\s+)?(.+)|look\s+up\s+(.+?)(?:\s+on\s+(?:chrome|google|the\s+web))?)$",
    re.IGNORECASE,
)
_SEARCH_BROWSER_RE = re.compile(r"\b(?:on\s+chrome|on\s+safari|on\s+browser|in\s+browser|in\s+chrome)\b")
_APPS_TYPO_RE = re.compile(r"\ba[po]os?\b")
_APPS_LIST_RE = re.compile(r"\b(?:what|which|list|show)\s+(?:all\s+)?(?:apps|applications|software|programs)\b.*?\b(?:installed|on\s+my\s+(?:laptop|mac|pc|computer))\b|\binstalled\s+(?:apps|applications|software|programs)\b|\bwhat\s+apps\s+do\s+i\s+have\b")
_APP_CHECK_RE = re.compile(r"\b(?:is\s+([a-zA-Z0-9_.\-]+)\s+(?:installed|there)|([a-zA-Z0-9_.\-]+)\s*\?\s*(?:is\s+not\s+there|not\s+there|not\s+installed))\b")
_REOPEN_RE = re.compile(r"^(?:reopen|reopen\s+it|open\s+again|open\s+it\s+again|open\s+that\s+again|launch\s+again|launch\s+it\s+again|start\s+again|start\s+it\s+again)$")
_WEB_NAV_RE = re.compile(r"^(?:open|launch|go\s+to)\s+(?:the\s+)?(.+?)(?:\s+(?:website|webpage|site))?(?:\s+(?:on|in|using)\s+(?:chrome|safari|browser|edge|firefox|google\s+chrome))?$")
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|my)\s+")
_WEB_WORD_RE = re.compile(r"\b(website|webpage|site)\b")
_WEB_BROWSER_END_RE = re.compile(r"\b(?:on|in|using)\s+(?:chrome|safari|browser|edge|firefox|google\s+chrome)$")
_DOMAIN_RE = re.compile(r"\.(com|org|net|in|io|ai|edu|ac\.in|gov)\b")
_URL_HOST_RE = re.compile(r"\.[a-z]{2,}(?:/.*)?$")
_APP_OPEN_RE = re.compile(r"^(?:open|launch|start|reopen)\s+(?:the\s+|my\s+)?([a-zA-Z0-9_.\-\s]+)$", re.IGNORECASE)
_APP_CLOSE_RE = re.compile(r"^(?:close|quit|exit|kill|stop)\s+(?:the\s+|my\s+)?([a-zA-Z0-9_.\-\s]+)$", re.IGNORECASE)
_APP_CLOSE_GUARD_RE = re.compile(r"\b(timer|alarm|routine|pomo|pomodoro|music|audio|volume|weather)\b")
_FOLDER_RE = re.compile(r"^(?:open|go\s+to)\s+(?:my\s+)?(documents|downloads|desktop|home|pictures|music)\s*(?:folder)?$")
_MATH_PCT_RE = re.compile(r"(?:what\s+is\s+|calculate\s+)?(\d+(?:\.\d+)?)\s*(?:percent|%)\s+of\s+(\d+(?:\.\d+)?)")
_MATH_SIMPLE_RE = re.compile(r"^(?:what(?:'s|\s+is)\s+|calculate\s+|compute\s+)?([\d.\s+\-*/()]+)$")
_RETRY_RE = re.compile(r"\b(it\s+)?(didn'?t|did\s+not|failed\s+to|couldn'?t)\s+(open|work|launch|start|run)\b")
_HELP_RE = re.compile(r"\b(what\s+can\s+you\s+do|help|features|capabilities)\b")
_U_WORD_RE = re.compile(r"\bu\b")
_R_WORD_RE = re.compile(r"\br\b")
_IDENTITY_RE = re.compile(r"\b(?:who\s+(?:are\s+you|made\s+you|created\s+you|built\s+you)|what\s+is\s+aura|who\s+is\s+aura|what\s+(?:llm\s+)?model|which\s+model|anthropic|openai|made\s+by\s+mdp|sukhman)\b")
_USER_IDENTITY_RE = re.compile(r"\b(?:what(?:'s|\s+is)\s+my\s+name|who\s+am\s+i)\b", re.IGNORECASE)
_THANKS_RE = re.compile(r"\b(thank\s+you|thanks|thx|awesome|great\s+job)\b")
_DAILY_NEWS_RE = re.compile(r"\b(?:top\s*(?:5|five)?\s*news|daily\s+news|latest\s+news|today'?s\s+news|news\s+headlines|read\s+news|check\s+(?:the\s+)?news)\b", re.IGNORECASE)
_DAILY_INSIGHTS_RE = re.compile(r"\b(?:daily\s+(?:digest|insights?|briefing|reflection)|focus\s+(?:digest|insights?|summary|reflection)|end\s+of\s+day\s+(?:summary|digest|insights?)|how\s+was\s+my\s+focus)\b", re.IGNORECASE)
_NOTES_QUIZ_RE = re.compile(r"\b(?:quiz\s+me(?:\s+(?:on|from))?(?:\s+(?:my|this|the|attached|uploaded))*\s*(?:notes?|pdf|docs?|document|file|slides?|ppt)?|viva\s+(?:questions|quiz)|test\s+me\s+(?:on|from)\s+(?:(?:my|this|the|attached|uploaded)\s+)*(?:notes?|pdf|file|document|slides?))\b", re.IGNORECASE)
_NOTES_SUMMARY_RE = re.compile(r"\b(?:summarize|summary\s+of|summarise)\s+(?:(?:my|this|the|attached|uploaded)\s+)*(?:notes|pdf|doc|docx|document|documents|file|files|image|img|photo|screenshot|excel|sheet|spreadsheet|ppt|pptx|slides?|presentation)\b", re.IGNORECASE)
_NOTES_ASK_RE = re.compile(r"\b(?:(?:from|in|of|about|inside|according\s+to)\s+(?:(?:my|this|the|these|those|attached|uploaded)\s+)+(?:notes|pdf|doc|docx|document|documents|file|files|image|img|screenshot|excel|sheet|spreadsheet|ppt|pptx|slides?|presentation)|search\s+(?:my|the)\s+notes|how\s+many\s+(?:pages|slides|sheets|rows|words)\s+(?:are\s+)?(?:there\s+)?(?:in\s+(?:(?:my|this|the|attached|uploaded)\s+)*(?:pdf|doc|docx|document|file|ppt|pptx|slides?|excel|sheet))?)\b", re.IGNORECASE)
_SERVER_STOP_RE = re.compile(
    r"^(?:please\s+)?(?:stop|quit|exit|shut\s*down|terminate)\s+(?:the\s+)?(?:aura(?:\s+server|\s+backend)?|local\s+(?:host|hosting|server))(?:\s+now)?$",
    re.IGNORECASE,
)


class AuraEngine:
    """High-efficiency orchestrator for A.U.R.A. 2.0."""

    def __init__(
        self,
        data_dir: Path,
        launcher,
        handlers_class,
        speech_class,
        llm: EmbeddedLLMEngine | None = None,
        db_path: Path | None = None,
        source_db_path: Path | None = None,
        bin_dir: Path | None = None,
        models_dir: Path | None = None,
        location_dir: Path | None = None,
        no_mmap: bool = False,
        on_shutdown=None,
    ):
        self.data_dir = Path(data_dir)
        self.on_shutdown = on_shutdown
        resolved_db = Path(db_path) if db_path else (self.data_dir / "aura.sqlite3")
        if db_path is None:
            self.data_dir.mkdir(parents=True, exist_ok=True)

        has_bin = (self.data_dir / "bin").exists()
        resolved_bin = Path(bin_dir) if bin_dir else ((self.data_dir if has_bin else self.data_dir.parent) / "bin")
        resolved_models = Path(models_dir) if models_dir else ((self.data_dir if has_bin else self.data_dir.parent) / "models")
        resolved_loc = Path(location_dir) if location_dir else self.data_dir

        self.db = Database(resolved_db, source_db_path=source_db_path)
        self.knowledge = KnowledgeBase(self.db, ocr_bin=resolved_bin / "aura-ocr")
        self.speaker = speech_class(on_status=lambda s: log.debug("Speech status: %s", s))
        self.stt = MacSpeechRecognizer(speech_app_path=resolved_bin / "AURASpeech.app")
        self.launcher = launcher()

        self._alerts_lock = threading.Lock()
        self._alerts: list[dict[str, Any]] = []
        self._alert_seq: int = 0
        self._log_count: int = 0

        self.reminders = ReminderService(self.db, on_notify=lambda t: self._emit_alert("Reminder", t))
        self.timers = TimerService(self.db, on_expire=lambda t: self._emit_alert("Timer", t))
        self.pomodoros = PomodoroService(self.db, on_phase_change=self._on_pomodoro_phase)
        self.screentime = ScreenTimeService(self.db)
        self.briefing = DailyBriefingService(self.db, self.screentime, self.pomodoros, self.timers)
        self.location = LocationService(resolved_loc)
        self.web = WebService(location_service=self.location)
        self.handlers = handlers_class(self.launcher, self.reminders, self.timers, self.pomodoros, location_service=self.location)
        self.routines = RoutineManager(self.handlers, self.pomodoros, self.timers)

        if llm is not None:
            self.llm = llm
        else:
            self.llm = EmbeddedLLMEngine(resolved_bin, resolved_models, no_mmap=no_mmap)

        try:
            self.llm.start()
        except Exception as exc:
            log.warning("Could not auto-start embedded LLM: %s", exc)

        # Pre-seed up to 6 recent conversational turns for immediate continuity
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT user_text, message FROM activity_log WHERE intent = 'llm_chat' AND user_text IS NOT NULL AND message IS NOT NULL ORDER BY id DESC LIMIT 6"
                ).fetchall()
                for r in reversed(rows):
                    self.llm.record_interaction(r["user_text"], r["message"])
            log.info("Loaded %d historical chat messages into LLM context.", len(self.llm._history))
        except Exception:
            pass

        self._last_app: str | None = None
        self._last_device_feature: str | None = None
        self.reminders.start()
        self.timers.start()
        self.pomodoros.start_worker()
        self.screentime.start()
        self.get_last_app()

    def _emit_alert(self, title: str, message: str):
        log.info("[%s] %s", title, message)
        with self._alerts_lock:
            self._alert_seq += 1
            self._alerts.append({"id": self._alert_seq, "title": title, "message": message})
            if len(self._alerts) > 12:
                self._alerts = self._alerts[-12:]
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        safe_title = f"A.U.R.A. · {title}".replace('"', '\\"')
        threading.Thread(
            target=lambda: subprocess.run(
                ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}" sound name "Glass"'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
            ),
            daemon=True,
        ).start()

    def _on_pomodoro_phase(self, text: str):
        self._emit_alert("Focus Session", text)
        if "completed" in text.lower():
            self.routines.current_routine = None

    def get_last_app(self) -> str | None:
        if self._last_app:
            return self._last_app
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT message FROM activity_log WHERE intent IN ('open_app', 'close_app') ORDER BY id DESC LIMIT 10"
                ).fetchall()
                for r in rows:
                    m = _LAST_APP_MSG_RE.search(r["message"] or "")
                    if m:
                        cand = m.group(1).strip()
                        if cand.lower() not in ("again", "it again", "it", "that", "this"):
                            self._last_app = cand
                            return cand
        except Exception:
            pass
        return None

    def resolve_contextual_app(self, candidate_raw: str) -> tuple[str | None, bool]:
        c = candidate_raw.strip().lower()
        if c in _CONTEXT_PRONOUNS:
            return self.get_last_app(), True
        if c.endswith(" again"):
            base = c[:-6].strip()
            return (self.get_last_app(), True) if (not base or base in _CONTEXT_PRONOUNS) else (base, False)
        if c.startswith("reopen "):
            base = c[7:].strip()
            return (self.get_last_app(), True) if (not base or base in _CONTEXT_PRONOUNS) else (base, False)
        return candidate_raw.strip(), False

    def is_informational_query(self, text: str) -> bool:
        s = text.strip().lower()
        if _INFO_Q_RE.search(s):
            return True
        padded = f" {s} "
        return any(s.startswith(q) or f" {q} " in padded for q in _INFO_PHRASES)

    def is_executable_aura_command(self, cmd: str) -> bool:
        c = (cmd or "").strip().lower()
        if not c or any(w in c for w in ("query", "select", "explain")):
            return False
        return any(p.match(c) for p in _CMD_PATTERNS)

    def extract_conversational_command(self, text: str) -> str | None:
        s = text.strip()
        if self.is_informational_query(s):
            return None
        cleaned = _PREFIX_NORM_RE.sub("", s).strip()
        cleaned = _SUFFIX_NORM_RE.sub("", cleaned).strip()
        cleaned = _TYPO_OFF_RE1.sub(r"\1 \2 off", cleaned)
        cleaned = _TYPO_OFF_RE2.sub(r"\1 off \2", cleaned)
        cleaned = _APP_DESC_RE1.sub("", cleaned)
        cleaned = _APP_DESC_RE2.sub(r"\1", cleaned)
        cleaned = _APP_DESC_RE3.sub(r"\1", cleaned)
        cleaned = _GERUND_RE.sub(lambda m: _GERUND_MAP.get(m.group(1).lower(), m.group(0)), cleaned)
        return cleaned if self.is_executable_aura_command(cleaned) else None

    def _normalize_query(self, text: str) -> tuple[str, str]:
        cleaned = text.strip()
        if _GREETING_RE.match(cleaned):
            return cleaned, cleaned.lower()
        norm = _PREFIX_NORM_RE.sub("", cleaned).strip()
        norm = _SUFFIX_NORM_RE.sub("", norm).strip().rstrip(".!?").strip()
        norm = _TYPO_OFF_RE1.sub(r"\1 \2 off", norm)
        norm = _TYPO_OFF_RE2.sub(r"\1 off \2", norm)
        # Clean STT misrecognitions
        norm = _STT_NIRF_RE.sub("NIRF ranking", norm)
        norm = _STT_RG_RE.sub("ResearchGate", norm)
        norm = _STT_SCOPUS_RE.sub("Scopus", norm)
        norm = _STT_FILLER_RE.sub("", norm)
        return cleaned, norm

    def _parse_delayed_command(self, text: str) -> tuple[str | None, int]:
        m1 = _DELAY_M1_RE.search(text)
        if m1:
            mult = 1 if m1.group(3)[0].lower() == "s" else (3600 if m1.group(3)[0].lower() == "h" else 60)
            return m1.group(1).strip(), int(m1.group(2)) * mult
        m2 = _DELAY_M2_RE.search(text)
        if m2:
            mult = 1 if m2.group(2)[0].lower() == "s" else (3600 if m2.group(2)[0].lower() == "h" else 60)
            return m2.group(3).strip(), int(m2.group(1)) * mult
        return None, 0

    def handle_query(self, text: str, original_text: str | None = None) -> dict[str, Any]:
        cleaned, norm = self._normalize_query(text)
        log_text = original_text or cleaned
        if not cleaned:
            return {"success": False, "message": "Please say or type a command."}

        # Delayed Command Execution (skip native 'remind me ... in ...' & alarms; bind to TimerService so cancel/stop aborts)
        delayed_action, delay_seconds = (
            (None, 0)
            if norm.lower().startswith(("remind ", "set alarm", "set an alarm"))
            else self._parse_delayed_command(norm)
        )
        if delayed_action and delay_seconds > 0 and self.is_executable_aura_command(delayed_action):
            mins, secs = divmod(delay_seconds, 60)
            time_str = f"{mins}m {secs}s" if mins else f"{secs} seconds"
            self.timers.create(
                delay_seconds,
                f"Delayed: {delayed_action.title()}",
                on_complete=lambda act=delayed_action, src=log_text: self._execute_delayed_action(act, src),
            )
            msg = f"Scheduled '{delayed_action.title()}' to execute in {time_str}. Countdown timer is active."
            self._log_activity(log_text, "delayed_command", True, msg)
            return {"success": True, "intent": "delayed_command", "message": msg, "data": {"action": delayed_action, "delay": delay_seconds}}

        # Compound Multi-Step Commands (e.g. "open WhatsApp and YouTube music", "mute and turn on dark mode")
        lowered = norm.lower()
        if not original_text and any(sep in lowered for sep in (" and then ", " then ", " after that ", " and ", ";", ", ")):
            raw_parts = [p.strip() for p in re.split(r"\b(?:and\s+then|then|after\s+that)\b|;\s*|,\s*and\s+|\s+and\s+|,\s*", norm, flags=re.IGNORECASE) if p.strip()]
            if len(raw_parts) >= 2:
                # Inherit leading verb (e.g. "open whatsapp and youtube music" -> "open youtube music")
                verb_m = re.match(r"^(open|launch|start|run|close|quit|kill|stop|mute|unmute)\s+", raw_parts[0], re.IGNORECASE)
                parts: list[str] = []
                for idx, p in enumerate(raw_parts):
                    if idx > 0 and verb_m and not self.is_executable_aura_command(p):
                        candidate = f"{verb_m.group(1)} {p}"
                        parts.append(candidate if self.is_executable_aura_command(candidate) else p)
                    else:
                        parts.append(p)
                if all(self.is_executable_aura_command(p) for p in parts):
                    messages, all_ok = [], True
                    for part in parts:
                        sub_res = self.handle_query(part, original_text=log_text)
                        if sub_res.get("message"):
                            messages.append(sub_res["message"])
                        all_ok = all_ok and sub_res.get("success", False)
                    return {"success": all_ok, "intent": "multi_step", "message": " ".join(messages).strip()}

        if not original_text:
            conv_cmd = self.extract_conversational_command(norm)
            if conv_cmd and conv_cmd.lower() != lowered:
                return self.handle_query(conv_cmd, original_text=log_text)

        now = datetime.now()
        is_info = self.is_informational_query(norm)

        # Standalone Greetings
        if _GREETING_RE.match(lowered):
            msg = "Hello! I am A.U.R.A. 2.0. How can I assist you with your tasks or routines today?"
            self._log_activity(log_text, "greeting", True, msg)
            return {"success": True, "intent": "greeting", "message": msg}

        # Screen Time & App Usage (must run before generic time_query regex)
        if _SERVER_STOP_RE.match(lowered) and not is_info:
            msg = "Shutting down A.U.R.A. local server cleanly. Your database has been saved."
            self._log_activity(log_text, "server_shutdown", True, msg)
            if callable(self.on_shutdown):
                threading.Timer(0.25, self.on_shutdown).start()
            return {"success": True, "intent": "server_shutdown", "message": msg}

        if _SCREEN_TIME_RE.search(lowered):
            summary = self.screentime.get_summary()
            msg = self.screentime.format_voice_report()
            self._log_activity(log_text, "screen_time_query", True, msg)
            return {"success": True, "intent": "screen_time_query", "message": msg, "data": summary}

        # Time, Date & Day
        m_time = _TIME_Q_RE.search(lowered)
        if m_time:
            city_raw = (m_time.group(1) or "").strip().lower()
            if city_raw and city_raw not in ("my area", "my city", "local", "now"):
                tz_name = _CITY_TIMEZONES.get(city_raw)
                if tz_name:
                    city_now = datetime.now(ZoneInfo(tz_name))
                    msg = f"It is currently {city_now.strftime('%I:%M %p')} in {city_raw.title()} ({city_now.strftime('%A, %B %d, %Y')})."
                    self._log_activity(log_text, "time_query", True, msg)
                    return {"success": True, "intent": "time_query", "message": msg}
                msg = f"I don't have an offline timezone mapping for '{city_raw.title()}'. My local time is {now.strftime('%I:%M %p')}."
                self._log_activity(log_text, "time_query", False, msg)
                return {"success": False, "intent": "time_query", "message": msg}
            msg = f"It is currently {now.strftime('%I:%M %p')} ({now.strftime('%A, %B %d, %Y')})."
            self._log_activity(log_text, "time_query", True, msg)
            return {"success": True, "intent": "time_query", "message": msg}

        if _DATE_Q_RE.search(lowered):
            msg = f"Today is {now.strftime('%A, %B %d, %Y')}."
            self._log_activity(log_text, "date_query", True, msg)
            return {"success": True, "intent": "date_query", "message": msg}

        if _DAY_Q_RE.search(lowered):
            msg = f"Today is {now.strftime('%A')}."
            self._log_activity(log_text, "day_query", True, msg)
            return {"success": True, "intent": "day_query", "message": msg}

        # Location Set & Query
        loc_set = _LOC_SET_RE1.search(lowered) or _LOC_SET_RE2.search(lowered)
        if loc_set and not is_info:
            new_city = loc_set.group(1).strip().title()
            if new_city and new_city.lower() not in ("here", "there", "unknown"):
                new_loc = self.location.set_manual_location(new_city)
                msg = f"Your location has been updated to {self.location.get_location_summary()}."
                self._log_activity(log_text, "set_location", True, msg)
                return {"success": True, "intent": "set_location", "message": msg, "data": new_loc}

        if _LOC_Q_RE.search(lowered):
            res = self.handlers.get_location()
            self._log_activity(log_text, "location_query", res.success, res.message)
            return {"success": res.success, "intent": "location_query", "message": res.message, "data": res.data}

        # Alarms & Reminders
        m_alarm = _ALARM_RE.search(lowered) if not is_info else None
        if m_alarm:
            hr = int(m_alarm.group(1))
            mn = int(m_alarm.group(2)) if m_alarm.group(2) else 0
            ampm = m_alarm.group(3).replace(".", "").lower() if m_alarm.group(3) else None
            if mn > 59 or (ampm and (hr < 1 or hr > 12)) or (not ampm and hr > 23):
                msg = f"Invalid alarm time '{hr}:{mn:02d}'. Please use a valid hour (0-23 or 1-12 am/pm) and minute (00-59)."
                self._log_activity(log_text, "set_alarm", False, msg)
                return {"success": False, "intent": "set_alarm", "message": msg}
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            elif not ampm and hr < 12 and now.hour >= 12 and hr <= (now.hour - 12):
                hr += 12
            target = now.replace(hour=hr, minute=mn, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            diff_secs = int((target - now).total_seconds())
            diff_h, diff_m = diff_secs // 3600, (diff_secs % 3600) // 60
            time_display = target.strftime("%I:%M %p")
            t_res = self.timers.create(diff_secs, label=f"Alarm ({time_display})")
            r_res = self.reminders.create(f"Alarm ({time_display})", target.isoformat())
            ok = t_res.success and r_res.success
            msg = f"Alarm set for {time_display} (in {f'{diff_h}h {diff_m}m' if diff_h > 0 else f'{diff_m} minutes'})." if ok else (r_res.message or t_res.message)
            self._log_activity(log_text, "set_alarm", ok, msg)
            return {"success": ok, "intent": "set_alarm", "message": msg}

        m_rel_rem = _REL_REM_RE.search(lowered) if not is_info else None
        if m_rel_rem:
            task, val, unit = m_rel_rem.group(1).strip(), int(m_rel_rem.group(2)), m_rel_rem.group(3)
            secs = val * 3600 if "hour" in unit else (val * 60 if "min" in unit else val)
            if secs <= 0:
                msg = "Reminder duration must be positive."
                self._log_activity(log_text, "create_reminder", False, msg)
                return {"success": False, "intent": "create_reminder", "message": msg}
            target = now + timedelta(seconds=secs)
            t_res = self.timers.create(secs, label=f"Reminder: {task}")
            r_res = self.reminders.create(task, target.isoformat())
            ok = t_res.success and r_res.success
            msg = f"Reminder set for '{task}' at {target.strftime('%I:%M %p')}." if ok else (r_res.message or t_res.message)
            self._log_activity(log_text, "create_reminder", ok, msg)
            return {"success": ok, "intent": "create_reminder", "message": msg}

        m_abs_rem = _ABS_REM_RE.search(lowered) if not is_info else None
        if m_abs_rem:
            task = m_abs_rem.group(1).strip()
            hr, mn = int(m_abs_rem.group(2)), int(m_abs_rem.group(3)) if m_abs_rem.group(3) else 0
            ampm = m_abs_rem.group(4).replace(".", "").lower() if m_abs_rem.group(4) else None
            if mn > 59 or (ampm and (hr < 1 or hr > 12)) or (not ampm and hr > 23):
                msg = f"Invalid reminder time '{hr}:{mn:02d}'. Please use a valid hour (0-23 or 1-12 am/pm) and minute (00-59)."
                self._log_activity(log_text, "create_reminder", False, msg)
                return {"success": False, "intent": "create_reminder", "message": msg}
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            target = now.replace(hour=hr, minute=mn, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            secs = int((target - now).total_seconds())
            t_res = self.timers.create(secs, label=f"Reminder: {task}")
            r_res = self.reminders.create(task, target.isoformat())
            ok = t_res.success and r_res.success
            msg = f"Reminder set for '{task}' at {target.strftime('%I:%M %p')}." if ok else (r_res.message or t_res.message)
            self._log_activity(log_text, "create_reminder", ok, msg)
            return {"success": ok, "intent": "create_reminder", "message": msg}

        # System Tools
        if _TRASH_RE.search(lowered) and not is_info:
            res = self.handlers.empty_trash()
            self._log_activity(log_text, "empty_trash", res.success, res.message)
            return {"success": res.success, "intent": "empty_trash", "message": res.message}

        if _SCREENSHOT_RE.search(lowered) and not is_info:
            res = self.handlers.take_screenshot()
            self._log_activity(log_text, "take_screenshot", res.success, res.message)
            return {"success": res.success, "intent": "take_screenshot", "message": res.message, "data": res.data}

        if _BATTERY_RE.search(lowered):
            res = self.handlers.get_battery()
            self._log_activity(log_text, "get_battery", res.success, res.message)
            return {"success": res.success, "intent": "get_battery", "message": res.message}

        if _LOCK_RE.search(lowered) and not is_info:
            res = self.handlers.lock_pc()
            self._log_activity(log_text, "lock_pc", res.success, res.message)
            return {"success": res.success, "intent": "lock_pc", "message": res.message}

        if (_SLEEP_RE.search(lowered) or lowered == "sleep") and not is_info:
            res = self.handlers.sleep_pc()
            self._log_activity(log_text, "sleep_pc", res.success, res.message)
            return {"success": res.success, "intent": "sleep_pc", "message": res.message}

        # System Appearance & Theme Auto-Adjustment (runs before weather regex)
        if _THEME_DARK_RE.search(lowered) and not is_info:
            update_os = any(w in lowered for w in ("mac", "system", "macos", "laptop"))
            res = self.handlers.set_appearance("dark", update_mac_os=update_os)
            self._log_activity(log_text, "theme_dark", res.success, res.message)
            return {"success": res.success, "intent": "theme_dark", "message": res.message, "ui_theme": "dark", "data": res.data}

        if _THEME_LIGHT_RE.search(lowered) and not is_info:
            update_os = any(w in lowered for w in ("mac", "system", "macos", "laptop"))
            res = self.handlers.set_appearance("light", update_mac_os=update_os)
            self._log_activity(log_text, "theme_light", res.success, res.message)
            return {"success": res.success, "intent": "theme_light", "message": res.message, "ui_theme": "light", "data": res.data}

        if _THEME_CHECK_RE.search(lowered):
            res = self.handlers.get_appearance()
            detected = res.data.get("ui_theme", "dark") if res.data else "dark"
            self._log_activity(log_text, "theme_check", res.success, res.message)
            return {"success": res.success, "intent": "theme_check", "message": res.message, "ui_theme": detected, "ui_theme_auto": True, "data": res.data}

        # Bluetooth & Wi-Fi Controls
        if _BT_ON_RE.search(lowered) and not is_info:
            res = self.handlers.set_bluetooth(True)
            self._last_device_feature = "bluetooth"
            self._log_activity(log_text, "bluetooth_on", res.success, res.message)
            return {"success": res.success, "intent": "bluetooth_on", "message": res.message}

        if _BT_OFF_RE.search(lowered) and not is_info:
            res = self.handlers.set_bluetooth(False)
            self._last_device_feature = "bluetooth"
            self._log_activity(log_text, "bluetooth_off", res.success, res.message)
            return {"success": res.success, "intent": "bluetooth_off", "message": res.message}

        if _BT_TOGGLE_RE.search(lowered) and not is_info:
            res = self.handlers.toggle_bluetooth()
            self._last_device_feature = "bluetooth"
            self._log_activity(log_text, "bluetooth_toggle", res.success, res.message)
            return {"success": res.success, "intent": "bluetooth_toggle", "message": res.message}

        if _BT_STATUS_RE.search(lowered):
            res = self.handlers.get_bluetooth()
            self._last_device_feature = "bluetooth"
            self._log_activity(log_text, "bluetooth_status", res.success, res.message)
            return {"success": res.success, "intent": "bluetooth_status", "message": res.message}

        if _WIFI_ON_RE.search(lowered) and not is_info:
            res = self.handlers.set_wifi(True)
            self._last_device_feature = "wifi"
            self._log_activity(log_text, "wifi_on", res.success, res.message)
            return {"success": res.success, "intent": "wifi_on", "message": res.message}

        if _WIFI_OFF_RE.search(lowered) and not is_info:
            res = self.handlers.set_wifi(False)
            self._last_device_feature = "wifi"
            self._log_activity(log_text, "wifi_off", res.success, res.message)
            return {"success": res.success, "intent": "wifi_off", "message": res.message}

        if _WIFI_STATUS_RE.search(lowered):
            res = self.handlers.get_wifi()
            self._last_device_feature = "wifi"
            self._log_activity(log_text, "wifi_status", res.success, res.message)
            return {"success": res.success, "intent": "wifi_status", "message": res.message}

        # Contextual Device Feature ("turn it off", "toggle it")
        if self._last_device_feature and not is_info:
            feat = self._last_device_feature
            if feat == "bluetooth" and _CTX_BT_NOT_OFF_RE.search(lowered):
                cur = self.handlers.get_bluetooth()
                if cur.data and cur.data.get("state") == "on":
                    self.handlers.set_bluetooth(False)
                    msg = "I checked the hardware controller: Bluetooth was still active. I have now turned Bluetooth completely off."
                else:
                    msg = "I verified the hardware controller: Bluetooth is confirmed turned off."
                self._log_activity(log_text, "bluetooth_off", True, msg)
                return {"success": True, "intent": "bluetooth_off", "message": msg}
            if feat == "bluetooth" and _CTX_BT_NOT_ON_RE.search(lowered):
                cur = self.handlers.get_bluetooth()
                if not (cur.data and cur.data.get("state") == "on"):
                    self.handlers.set_bluetooth(True)
                    msg = "I checked the hardware controller: Bluetooth was off. I have now turned Bluetooth on."
                else:
                    msg = "I verified the hardware controller: Bluetooth is confirmed turned on."
                self._log_activity(log_text, "bluetooth_on", True, msg)
                return {"success": True, "intent": "bluetooth_on", "message": msg}
            if _CTX_IT_OFF_RE.search(lowered):
                res = self.handlers.set_bluetooth(False) if feat == "bluetooth" else self.handlers.set_wifi(False)
                self._log_activity(log_text, f"{feat}_off", res.success, res.message)
                return {"success": res.success, "intent": f"{feat}_off", "message": res.message}
            if _CTX_IT_ON_RE.search(lowered):
                res = self.handlers.set_bluetooth(True) if feat == "bluetooth" else self.handlers.set_wifi(True)
                self._log_activity(log_text, f"{feat}_on", res.success, res.message)
                return {"success": res.success, "intent": f"{feat}_on", "message": res.message}
            if _CTX_IT_TOGGLE_RE.search(lowered):
                res = self.handlers.toggle_bluetooth() if feat == "bluetooth" else self.handlers.toggle_wifi()
                self._log_activity(log_text, f"{feat}_toggle", res.success, res.message)
                return {"success": res.success, "intent": f"{feat}_toggle", "message": res.message}

        # Live Weather & YouTube
        if _WEATHER_RE.search(lowered):
            weather_msg = self.web.get_live_weather(norm)
            self._log_activity(log_text, "weather_query", True, weather_msg)
            return {"success": True, "intent": "weather_query", "message": weather_msg}

        yt_match = (_YT_Q_RE1.search(norm) or _YT_Q_RE2.search(norm)) if not is_info else None
        if yt_match:
            q = yt_match.group(1).strip()
            res = self.handlers.search_youtube(q)
            msg = f"Searching YouTube for '{q}'."
            self._log_activity(log_text, "search_youtube", True, msg)
            return {"success": True, "intent": "search_youtube", "message": msg, "data": res.data}

        if _YT_MUSIC_RE.search(lowered) and not is_info:
            self.handlers.open_shortcut("youtube_music")
            msg = "Opening YouTube Music in your browser."
            self._log_activity(log_text, "open_youtube_music", True, msg)
            return {"success": True, "intent": "open_youtube_music", "message": msg}

        if _YT_OPEN_RE.match(lowered) and not is_info:
            self.handlers.open_shortcut("youtube")
            msg = "Opening YouTube in your browser."
            self._log_activity(log_text, "open_youtube", True, msg)
            return {"success": True, "intent": "open_youtube", "message": msg}

        # Stop Active Modes / Sessions
        if _STOP_MODE_RE.search(lowered) and not is_info:
            stopped_mode = self.routines.stop_all_active_modes()
            if stopped_mode:
                msg = f"{stopped_mode} has been stopped."
                self._log_activity(log_text, "stop_routine", True, msg)
                return {"success": True, "intent": "cancel_routine", "message": msg}
            if self.timers.list_active():
                res = self.timers.cancel_all()
                self._log_activity(log_text, "clear_all_timers", res.success, res.message)
                return {"success": res.success, "intent": "clear_all_timers", "message": res.message}

        # Study & Coding Modes
        if _STUDY_OFF_RE.search(lowered) and not is_info:
            return self.cancel_routine("study_mode")
        if _STUDY_ON_RE.search(lowered) and not is_info:
            return self.trigger_routine("study_mode")
        if _CODING_OFF_RE.search(lowered) and not is_info:
            return self.cancel_routine("coding_mode")
        if _CODING_ON_RE.search(lowered) and not is_info:
            return self.trigger_routine("coding_mode")

        # Pomodoro & Timers
        focus_match = (_POMO_START_RE1.search(lowered) or _POMO_START_RE2.search(lowered)) if not is_info else None
        if focus_match:
            work_mins = int(focus_match.group(1)) if focus_match.lastindex and focus_match.group(1) else 25
            if work_mins < 1 or work_mins > 360:
                msg = "Pomodoro duration must be between 1 and 360 minutes."
                self._log_activity(log_text, "start_pomodoro", False, msg)
                return {"success": False, "intent": "start_pomodoro", "message": msg}
            prev_mode = self.routines.stop_all_active_modes()
            res = self.pomodoros.start(work_minutes=work_mins, break_minutes=5)
            msg = f"The previous mode ({prev_mode}) has been stopped. {res.message}" if prev_mode and res.success else res.message
            self._log_activity(log_text, "start_pomodoro", res.success, msg)
            return {"success": res.success, "intent": "start_pomodoro", "message": msg}
        if _POMO_STOP_RE.search(lowered) and not is_info:
            res = self.pomodoros.cancel()
            self._log_activity(log_text, "cancel_pomodoro", res.success, res.message)
            return {"success": res.success, "intent": "cancel_pomodoro", "message": res.message}

        if _TIMERS_CLEAR_RE.search(lowered) and not is_info:
            res = self.timers.cancel_all()
            self._log_activity(log_text, "clear_all_timers", res.success, res.message)
            return {"success": res.success, "intent": "clear_all_timers", "message": res.message}
        if _TIMER_CANCEL_RE.search(lowered) and not is_info:
            res = self.timers.cancel()
            self._log_activity(log_text, "cancel_timer", res.success, res.message)
            return {"success": res.success, "intent": "cancel_timer", "message": res.message}

        timer_match = _TIMER_SET_RE.search(lowered) if not is_info else None
        if timer_match:
            val_raw = timer_match.group(1) or timer_match.group(3)
            unit = timer_match.group(2) or timer_match.group(4)
            val = int(val_raw)
            secs = val * 3600 if unit.startswith("h") else (val * 60 if unit.startswith("m") else val)
            res = self.timers.create(secs, label="Timer")
            self._log_activity(log_text, "set_timer", res.success, res.message)
            return {"success": res.success, "intent": "set_timer", "message": res.message}

        # Audio & Media
        if _VOL_STATUS_RE.search(lowered):
            vol = self.handlers.get_volume()
            msg = f"System volume is currently at {vol}%."
            self._log_activity(log_text, "volume_status", True, msg)
            return {"success": True, "intent": "volume_status", "message": msg, "data": {"volume": vol}}
        vol_match = _VOL_SET_RE.search(lowered) if not is_info else None
        if vol_match:
            res = self.handlers.set_volume(int(vol_match.group(1)))
            self._log_activity(log_text, "set_volume", res.success, res.message)
            return {"success": res.success, "intent": "set_volume", "message": res.message}
        if _MUTE_RE.search(lowered) and not is_info:
            res = self.handlers.volume_mute()
            self._log_activity(log_text, "volume_mute", res.success, res.message)
            return {"success": res.success, "intent": "volume_mute", "message": res.message}
        if lowered in ("volume up", "louder", "turn up the volume", "turn volume up") and not is_info:
            res = self.handlers.volume_up()
            return {"success": res.success, "intent": "volume_up", "message": res.message}
        if lowered in ("volume down", "quieter", "turn down the volume", "turn volume down") and not is_info:
            res = self.handlers.volume_down()
            return {"success": res.success, "intent": "volume_down", "message": res.message}
        if _MEDIA_PLAY_RE.search(lowered) and not is_info:
            res = self.handlers.toggle_spotify()
            return {"success": res.success, "intent": "toggle_spotify", "message": res.message}
        if _MEDIA_NEXT_RE.search(lowered) and not is_info:
            res = self.handlers.media_next()
            return {"success": res.success, "intent": "media_next", "message": res.message}
        if _MEDIA_PREV_RE.search(lowered) and not is_info:
            res = self.handlers.media_previous()
            return {"success": res.success, "intent": "media_previous", "message": res.message}

        # Feature 5: End-of-Day Spoken AI Insights & Top 5 Daily News
        if _DAILY_NEWS_RE.search(lowered):
            news_res = self.briefing.get_top_news(limit=5, force_refresh=True)
            if news_res.get("success") and news_res.get("items"):
                if news_res.get("offline"):
                    header = "Your device is offline — the network is not connected. Showing previously saved headlines:"
                else:
                    header = f"Top 5 Daily News ({news_res.get('feed_name', 'Live')}):"
                lines = [header]
                for item in news_res["items"]:
                    lines.append(f"{item['rank']}. {item['title']} ({item['source']})")
                msg = "\n".join(lines)
            else:
                msg = news_res.get("error") or "Your device is offline — the network is not connected. Connect to Wi-Fi to fetch the latest daily news."
            self._log_activity(log_text, "daily_news", bool(news_res.get("success")), msg)
            return {"success": bool(news_res.get("success")), "intent": "daily_news", "message": msg, "data": news_res}

        if _DAILY_INSIGHTS_RE.search(lowered):
            ins = self.briefing.generate_insights(llm_engine=self.llm, force_refresh=True)
            msg = ins.get("summary", "Unable to generate daily insights.")
            self._log_activity(log_text, "daily_insights", True, msg)
            return {"success": True, "intent": "daily_insights", "message": msg, "data": ins}

        # File upload capability & unsupported audio/video guard
        if re.search(r"\b(?:mp3|wav|m4a|aac|flac|ogg|mp4|mov|avi|mkv|audio\s+file|video\s+file)\b", lowered) and re.search(
            r"\b(?:transcribe|transcription|upload|attach|analyze|analyse|read|send|support|process)\b", lowered
        ):
            msg = (
                "Audio and video files (such as MP3, WAV, or MP4) are not supported for upload or transcription. "
                "You can attach PDF, Image (PNG/JPG/WEBP/HEIC), Word (DOCX/DOC/RTF), Excel/CSV (XLSX/CSV/TSV), "
                "PowerPoint (PPTX), or Text/Markdown/Code files."
            )
            self._log_activity(log_text, "file_capabilities", True, msg)
            return {"success": True, "intent": "file_capabilities", "message": msg}

        if re.search(r"\b(?:what|which)\b.*\b(?:file\s*types?|files|formats?)\b.*\b(?:can\s+(?:you|u)|do\s+(?:you|u)|you|u)?\s*(?:analyze|analyse|read|support|accept|process|upload|handle)\b", lowered):
            msg = (
                "I can analyze: PDF (.pdf), Images (.png, .jpg, .jpeg, .webp, .heic, .bmp, .tiff via OCR), "
                "Word (.docx, .doc, .rtf, .odt), Excel & Spreadsheets (.xlsx, .xlsm, .csv, .tsv), "
                "PowerPoint (.pptx), and Text/Markdown/Code files (.txt, .md, .json, .html, .py, .js, etc.). "
                "Audio and video files (like MP3 or MP4) are not supported."
            )
            self._log_activity(log_text, "file_capabilities", True, msg)
            return {"success": True, "intent": "file_capabilities", "message": msg}

        # Feature 4: Offline Notes & PDF Second Brain + Viva Quizzer
        if _NOTES_QUIZ_RE.search(lowered):
            qres = self.knowledge.generate_viva_quiz(self.llm, count=5, topic=norm)
            self._log_activity(log_text, "notes_viva_quiz", qres["success"], qres["message"])
            return {"success": qres["success"], "intent": "notes_viva_quiz", "message": qres["message"], "data": qres}

        if _NOTES_SUMMARY_RE.search(lowered):
            sres = self.knowledge.summarize_notes(self.llm)
            self._log_activity(log_text, "notes_summary", sres["success"], sres["message"])
            return {"success": sres["success"], "intent": "notes_summary", "message": sres["message"], "data": sres}

        if _NOTES_ASK_RE.search(lowered):
            ares = self.knowledge.answer_query(norm, self.llm)
            self._log_activity(log_text, "notes_qa", ares["success"], ares["message"])
            return {"success": ares["success"], "intent": "notes_qa", "message": ares["message"], "data": ares}

        # Website Shortcuts & Search
        ws_match = _QUICK_SHORTCUT_RE.match(lowered) if not is_info else None
        if ws_match:
            ws = ws_match.group(1)
            res = self.handlers.open_shortcut(ws)
            self._log_activity(log_text, f"open_{ws}", True, res.message)
            return {"success": True, "intent": f"open_{ws}", "message": res.message}

        search_match = _SEARCH_RE.search(norm) if not is_info else None
        if search_match:
            q = next((g.strip() for g in search_match.groups() if g and g.strip()), None)
            if q and not _INFO_Q_RE.search(q.lower()):
                if _SEARCH_BROWSER_RE.search(lowered):
                    self.handlers.search_web(q)
                    msg = f"Searching for '{q}' on your browser."
                    self._log_activity(log_text, "search_web", True, msg)
                    return {"success": True, "intent": "search_web", "message": msg}
                web_answer = self.web.answer_with_live_web(q, self.llm)
                if web_answer:
                    self._log_activity(log_text, "live_web", True, web_answer)
                    return {"success": True, "intent": "live_web", "message": web_answer}

        # App Discovery & Management
        typo_apps = _APPS_TYPO_RE.sub("apps", lowered)
        if _APPS_LIST_RE.search(typo_apps):
            res = self.handlers.get_installed_apps()
            self._log_activity(log_text, "list_installed_apps", res.success, res.message)
            return {"success": res.success, "intent": "list_installed_apps", "message": res.message}

        check_match = _APP_CHECK_RE.search(lowered)
        if check_match:
            cand = (check_match.group(1) or check_match.group(2)).strip()
            if cand.lower() in _CONTEXT_PRONOUNS:
                cand = self.get_last_app() or ""
                if not cand:
                    msg = "Which application would you like me to check?"
                    self._log_activity(log_text, "app_status", False, msg)
                    return {"success": False, "intent": "app_status", "message": msg}
            if cand.lower() not in ("there",):
                is_inst = self.launcher.is_app_installed(cand)
                msg = f"Yes, {cand.title()} is installed on your computer." if is_inst else f"No, {cand.title()} is not installed on your computer."
                self._log_activity(log_text, "app_status", True, msg)
                return {"success": True, "intent": "app_status", "message": msg}

        if _REOPEN_RE.match(lowered) and not is_info:
            target = self.get_last_app()
            if target:
                ok, msg = self.launcher.launch(target)
                if ok:
                    self._last_app = target
                self._log_activity(log_text, "open_app", ok, msg)
                return {"success": ok, "intent": "open_app", "message": f"Opening {target.title()} again." if ok else msg}
            return {"success": False, "intent": "open_app", "message": "Which app would you like me to open?"}

        # Built-in AURA UI Modal Shortcuts
        _UI_MODAL_MAP = {
            "reset studio": ("open_restart_studio", "Opening Cognitive Reset Studio."),
            "cognitive reset": ("open_restart_studio", "Opening Cognitive Reset Studio."),
            "restart studio": ("open_restart_studio", "Opening Cognitive Reset Studio."),
            "daily headlines": ("open_briefing", "Opening Top 5 Daily Headlines."),
            "daily news": ("open_briefing", "Opening Top 5 Daily Headlines."),
            "add files": ("open_notes", "Opening Add Files."),
            "screen time breakdown": ("open_screentime", "Opening Screen Time breakdown."),
        }
        if not is_info and re.match(r"^(?:open|launch|show)\s+(?:the\s+)?(.+)$", lowered):
            ui_cand = re.sub(r"^(?:open|launch|show)\s+(?:the\s+)?", "", lowered).strip()
            if ui_cand in _UI_MODAL_MAP:
                ui_act, ui_msg = _UI_MODAL_MAP[ui_cand]
                self._log_activity(log_text, "ui_action", True, ui_msg)
                return {"success": True, "intent": "ui_action", "message": ui_msg, "ui_action": ui_act}

        # Website / Research Portal Navigation
        web_nav = _WEB_NAV_RE.match(lowered) if not is_info else None
        if web_nav:
            raw_target = _LEADING_ARTICLE_RE.sub("", web_nav.group(1).strip()).strip()
            has_explicit_web = (
                bool(_WEB_WORD_RE.search(lowered))
                or bool(_WEB_BROWSER_END_RE.search(lowered))
                or bool(_DOMAIN_RE.search(raw_target))
                or raw_target in _KNOWN_WEB_TARGETS
            )
            if has_explicit_web and raw_target not in ("chrome", "safari", "browser", "edge", "firefox", "google chrome", "it", "that", "this"):
                if raw_target in _KNOWN_WEB_TARGETS:
                    site_title, site_url = _KNOWN_WEB_TARGETS[raw_target]
                    self.handlers.open_url(site_url)
                    msg = f"Opening {site_title} in your browser."
                    self._log_activity(log_text, "open_website", True, msg)
                    return {"success": True, "intent": "open_website", "message": msg, "url": site_url}
                if _URL_HOST_RE.search(raw_target):
                    target_url = raw_target if raw_target.startswith(("http://", "https://")) else f"https://{raw_target}"
                    self.handlers.open_url(target_url)
                    msg = f"Opening {raw_target} in your browser."
                    self._log_activity(log_text, "open_website", True, msg)
                    return {"success": True, "intent": "open_website", "message": msg, "url": target_url}
                self.handlers.search_web(f"{raw_target} website" if not raw_target.endswith("website") else raw_target)
                msg = f"Searching for '{raw_target}' in your browser."
                self._log_activity(log_text, "open_website", True, msg)
                return {"success": True, "intent": "open_website", "message": msg}

        # Direct App Launch / Close & Folders
        app_match = _APP_OPEN_RE.match(norm) if not is_info else None
        if app_match:
            target_app, is_ctx = self.resolve_contextual_app(app_match.group(1).strip())
            if is_ctx and not target_app:
                return {"success": False, "intent": "open_app", "message": "Which app would you like me to open?"}
            if target_app and not _INFO_Q_RE.search(target_app.lower()):
                ok, msg = self.launcher.launch(target_app)
                if ok:
                    self._last_app = target_app
                self._log_activity(log_text, "open_app", ok, msg)
                return {"success": ok, "intent": "open_app", "message": msg}

        close_match = _APP_CLOSE_RE.match(norm) if not is_info else None
        if close_match:
            target_app, is_ctx = self.resolve_contextual_app(close_match.group(1).strip())
            if is_ctx and not target_app:
                return {"success": False, "intent": "close_app", "message": "Which app would you like me to close?"}
            if target_app and not _APP_CLOSE_GUARD_RE.search(target_app.lower()):
                ok, msg = self.launcher.close(target_app)
                if ok:
                    self._last_app = target_app
                self._log_activity(log_text, "close_app", ok, msg)
                return {"success": ok, "intent": "close_app", "message": msg}

        folder_match = _FOLDER_RE.match(lowered) if not is_info else None
        if folder_match:
            res = self.handlers.open_known_folder(folder_match.group(1))
            self._log_activity(log_text, f"open_{folder_match.group(1)}", res.success, res.message)
            return {"success": res.success, "intent": f"open_{folder_match.group(1)}", "message": res.message}

        # Safe Math
        pct_match = _MATH_PCT_RE.search(lowered)
        if pct_match:
            res_val = (float(pct_match.group(1)) / 100.0) * float(pct_match.group(2))
            msg = f"{float(pct_match.group(1)):g}% of {float(pct_match.group(2)):g} is {res_val:g}."
            self._log_activity(log_text, "math_query", True, msg)
            return {"success": True, "intent": "math_query", "message": msg}

        simple_math = _MATH_SIMPLE_RE.match(norm)
        if simple_math and any(op in norm for op in ("+", "-", "*", "/")):
            expr = simple_math.group(1).strip()
            try:
                calc_res = eval(expr, {"__builtins__": None}, {})
                msg = f"{expr} = {calc_res:g}"
                self._log_activity(log_text, "math_query", True, msg)
                return {"success": True, "intent": "math_query", "message": msg}
            except ZeroDivisionError:
                msg = "Cannot divide by zero."
                self._log_activity(log_text, "math_query", False, msg)
                return {"success": False, "intent": "math_query", "message": msg}
            except SyntaxError:
                msg = f"'{expr}' is an incomplete math expression. Please enter a complete expression (for example, 12 + 34)."
                self._log_activity(log_text, "math_query", False, msg)
                return {"success": False, "intent": "math_query", "message": msg}
            except Exception:
                pass

        # Capabilities, Identity & Politeness
        if _RETRY_RE.search(lowered):
            msg = "I apologize for that! Specify the exact app name (for example, 'open WhatsApp' or 'open Chrome') and I will retry."
            self._log_activity(log_text, "followup_retry", True, msg)
            return {"success": True, "intent": "followup_retry", "message": msg}

        if _HELP_RE.search(lowered):
            msg = (
                "Here is what A.U.R.A. 2.0 can do:\n"
                "• Applications: 'open WhatsApp', 'open Chrome', 'close Spotify'\n"
                "• Pomodoro & Timers: 'start 25m pomodoro', 'set timer for 10 minutes', 'set alarm for 7am'\n"
                "• Modes: 'start study mode', 'start coding mode', or type 'stop' to end any active mode\n"
                "• System & Media: 'check battery', 'take screenshot', 'wifi/bluetooth status', 'play spotify'\n"
                "• Live Web & AI: Ask live questions, weather, math, or any general knowledge!"
            )
            self._log_activity(log_text, "help_query", True, msg)
            return {"success": True, "intent": "help_query", "message": msg}

        norm_u = _R_WORD_RE.sub("are", _U_WORD_RE.sub("you", lowered))
        if _USER_IDENTITY_RE.search(lowered):
            msg = "Your name is Sukhman — creator of A.U.R.A. 2.0 (VIT Chennai MDP Batch 611)."
            self._log_activity(log_text, "user_identity_query", True, msg)
            return {"success": True, "intent": "user_identity_query", "message": msg}

        if _IDENTITY_RE.search(norm_u):
            msg = "I am A.U.R.A. 2.0 (Adaptive User-Centric Responsive Assistant), built by Sukhman (VIT Chennai MDP Batch 611), powered 100% locally on your device."
            self._log_activity(log_text, "identity_query", True, msg)
            return {"success": True, "intent": "identity_query", "message": msg}

        if _THANKS_RE.search(lowered):
            msg = "You're very welcome! Let me know whenever you need anything else."
            self._log_activity(log_text, "politeness", True, msg)
            return {"success": True, "intent": "politeness", "message": msg}

        # Live Web Query Fast-Path (never fall back to offline 0.8B guesses on real-time queries)
        if self.web.is_live_web_query(norm):
            web_reply = self.web.answer_with_live_web(norm, self.llm)
            if web_reply:
                self._log_activity(log_text, "live_web", True, web_reply)
                return {"success": True, "intent": "live_web", "message": web_reply}
            msg = "I could not retrieve live web results for that right now. Please check your internet connection or try searching in your browser."
            self._log_activity(log_text, "live_web", False, msg)
            return {"success": False, "intent": "live_web", "message": msg}

        # Agentic Planner (ONLY invoked when query actually contains desktop action hints!)
        if not original_text and not self.is_informational_query(norm) and _ACTION_HINT_RE.search(norm):
            planned = [
                a for a in self.llm.plan_agentic_actions(norm)
                if self.is_executable_aura_command(a)
            ]
            if planned:
                messages, all_ok = [], True
                for action in planned:
                    res = self.handle_query(action, original_text=log_text)
                    if res.get("message"):
                        messages.append(res["message"])
                    all_ok = all_ok and res.get("success", False)
                if messages:
                    return {"success": all_ok, "intent": "agentic_plan", "message": " ".join(messages).strip(), "steps": planned}

        # Direct Conversational LLM Response (automatically includes attached files if any are uploaded)
        notes_context_str = ""
        attached_docs = self.knowledge.list_documents()
        if attached_docs:
            # If user mentions a specific attached filename/stem, scope to that document
            target_doc_id = None
            for d in attached_docs:
                stem = Path(d["filename"]).stem.lower()
                if stem and (stem in lowered or d["filename"].lower() in lowered):
                    target_doc_id = d["id"]
                    break

            if any(w in lowered for w in ("summarize", "summarise", "summary", "overview", "tl;dr")):
                chunks = self.knowledge._sample_spread_chunks(limit=6, doc_id=target_doc_id)
            else:
                chunks = self.knowledge.search_chunks(norm, limit=4, doc_id=target_doc_id)
            excerpts_str, _ = self.knowledge._build_context(chunks, max_total_chars=5000)
            inventory = "\n".join(
                f"- {d['filename']} (Type: {d['file_ext']}, {d['chunk_count']} chunks)"
                for d in attached_docs
            )
            notes_context_str = f"Currently Attached Files ({len(attached_docs)}):\n{inventory}\n\n{excerpts_str}"

        chat_context = {
            "active_pomodoro": self.pomodoros.get_status(),
            "active_timers": self.timers.list_active(),
            "location": self.location.get_location_summary(),
            "notes_context": notes_context_str,
        }
        reply = self.llm.generate_chat_response(
            norm,
            system_context=chat_context,
        )

        # Fallback to live web if local LLM reports knowledge/internet cutoff
        reply_lower = reply.lower()
        if any(phrase in reply_lower for phrase in _REALTIME_LIMIT_PHRASES):
            web_reply = self.web.answer_with_live_web(norm, self.llm)
            if web_reply:
                self._log_activity(log_text, "live_web", True, web_reply)
                return {"success": True, "intent": "live_web", "message": web_reply}

        self._log_activity(log_text, "llm_chat", True, reply)
        return {"success": True, "intent": "llm_chat", "message": reply, "is_conversational": True}

    def trigger_routine(self, routine_name: str) -> dict[str, Any]:
        routine_map = {
            "study_mode": self.routines.study_mode,
            "coding_mode": self.routines.coding_mode,
        }
        fn = routine_map.get(routine_name)
        if not fn:
            return {"success": False, "intent": "routine_error", "message": f"Routine '{routine_name}' not found."}
        res = fn()
        self._log_activity(routine_name, f"routine_{routine_name}", res.success, res.message)
        return {"success": res.success, "intent": f"routine_{routine_name}", "message": res.message, "data": res.data}

    def cancel_routine(self, routine_name: str) -> dict[str, Any]:
        res = self.routines.cancel_routine(routine_name)
        self._log_activity(routine_name, "routine_cancel", res.success, res.message)
        return {"success": res.success, "intent": "routine_cancel", "message": res.message}

    def get_system_state(self) -> dict[str, Any]:
        """Ultra-fast zero-subprocess UI polling snapshot."""
        with self._alerts_lock:
            alerts = list(self._alerts)
        return {
            "active_timers": self.timers.list_active(),
            "active_pomodoro": self.pomodoros.get_status(),
            "active_routine": self.routines.current_routine,
            "screen_time": self.screentime.get_summary(),
            "system_theme": self.handlers.get_system_theme(),
            "alerts": alerts,
        }

    def get_voices(self) -> list[dict]:
        return self.speaker.get_available_voices()

    def clear_conversation_history(self) -> dict[str, Any]:
        self.llm.clear_history()
        self.knowledge.clear_documents()
        try:
            with self.db.connect() as conn:
                conn.execute("DELETE FROM activity_log WHERE intent = 'llm_chat'")
        except Exception:
            pass
        return {"success": True, "message": "Conversation history and attached files cleared."}

    def _execute_delayed_action(self, action: str, source_text: str):
        try:
            res = self.handle_query(action)
            msg = res.get("message") or f"Executed '{action}'."
            self._emit_alert("Scheduled Action", msg)
        except Exception as exc:
            log.exception("Delayed action '%s' failed: %s", action, exc)

    def shutdown(self):
        """Stops all background workers, shuts down LLM, and closes/checkpoints SQLite."""
        for fn in (self.reminders.stop, self.timers.stop, self.pomodoros.stop_worker, self.screentime.stop):
            try:
                fn()
            except Exception:
                pass
        if getattr(self, "stt", None):
            try:
                self.stt.stop_listening()
            except Exception:
                pass
        if getattr(self, "llm", None):
            try:
                self.llm.shutdown()
            except Exception:
                pass
        try:
            self.db.close_all()
        except Exception:
            pass

    def _log_activity(self, text: str, intent: str, success: bool, message: str):
        if intent == "llm_chat":
            try:
                self.llm.record_interaction(text, message)
            except Exception:
                pass
        try:
            with self.db.connect() as conn:
                conn.execute(
                    "INSERT INTO activity_log (timestamp, user_text, intent, success, message) VALUES (?, ?, ?, ?, ?)",
                    (datetime.now().isoformat(), text, intent, 1 if success else 0, message),
                )
            self._log_count += 1
            if self._log_count >= 50:
                self._log_count = 0
                self.db.prune_activity_log(300)
        except Exception:
            pass
            log.debug("Activity log failed", exc_info=True)
