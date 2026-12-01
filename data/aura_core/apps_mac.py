from __future__ import annotations
import logging
from pathlib import Path
import re
import subprocess
import time

log = logging.getLogger(__name__)

COMMON_ALIASES = {
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "code": "Visual Studio Code",
    "spotify": "Spotify",
    "terminal": "Terminal",
    "iterm": "iTerm",
    "calculator": "Calculator",
    "calendar": "Calendar",
    "notes": "Notes",
    "safari": "Safari",
    "finder": "Finder",
    "music": "Music",
    "mail": "Mail",
    "messages": "Messages",
    "slack": "Slack",
    "discord": "Discord",
    "notion": "Notion",
    "zoom": "zoom.us",
    "word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "system settings": "System Settings",
    "settings": "System Settings",
    "activity monitor": "Activity Monitor",
    "task manager": "Activity Monitor",
    "photos": "Photos",
    "reminders": "Reminders",
    "maps": "Maps",
    "app store": "App Store",
    "appstore": "App Store",
}

_LS_APP_BLOCK_RE = re.compile(
    r'^\s*\d+\)\s+"([^"]+)"[^\n]*\n(.*?)(?=^\s*\d+\)\s+"|\Z)',
    re.MULTILINE | re.DOTALL,
)


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


class MacAppLauncher:
    """Discovers, launches, and quits applications dynamically on macOS."""

    def __init__(self):
        self._installed_apps: dict[str, str] = {}
        self._last_scan_ts: float = 0.0
        self.refresh(force=True)

    def refresh(self, force: bool = False):
        """Scans standard macOS application directories (cached for 60s)."""
        now = time.time()
        if not force and self._installed_apps and (now - self._last_scan_ts) < 60.0:
            return
        self._installed_apps.clear()
        search_dirs = (
            Path("/Applications"),
            Path("/System/Applications"),
            Path("/System/Applications/Utilities"),
            Path.home() / "Applications",
        )
        for root in search_dirs:
            if root.exists():
                for app in root.glob("*.app"):
                    self._installed_apps[app.stem.lower()] = str(app)
        self._last_scan_ts = now

    def _find_installed_match(self, normalized: str) -> tuple[str, str] | None:
        self.refresh()
        if normalized in self._installed_apps:
            p = self._installed_apps[normalized]
            return Path(p).stem, p

        # Require >= 3 chars for partial matching so 'it' or 'a' never falsely matches 'Antigravity'
        if len(normalized) < 3:
            return None

        # Prefer word/prefix boundary matches first
        for name, path in self._installed_apps.items():
            words = name.split()
            if name.startswith(normalized) or any(w.startswith(normalized) for w in words):
                return Path(path).stem, path

        for name, path in self._installed_apps.items():
            if normalized in name:
                return Path(path).stem, path
        return None

    def resolve(self, app_id: str) -> tuple[str | None, str]:
        """Resolves an app_id or alias to an installed app name or path."""
        normalized = app_id.strip().lower()

        if normalized in COMMON_ALIASES:
            canonical = COMMON_ALIASES[normalized]
            return canonical, canonical

        matched = self._find_installed_match(normalized)
        if matched:
            return matched

        return normalized.title(), normalized.title()

    def launch(self, app_id: str) -> tuple[bool, str]:
        clean = app_id.strip().lower()
        if clean in ("it", "again", "it again", "that", "this"):
            return False, "Please specify the app name you would like to open."

        display_name, target = self.resolve(app_id)
        try:
            cmd = ["open", "-a", target] if not target.startswith("/") else ["open", target]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0)
            if res.returncode == 0:
                return True, f"Opening {display_name}."
            log.warning("open command returned non-zero for %s: %s", display_name, res.stderr)
            return False, f"Could not find or launch application '{display_name}'."
        except Exception as exc:
            log.exception("Failed to launch app %s", app_id)
            return False, f"Could not launch {display_name}: {exc}"

    @staticmethod
    def _find_running_bundle_id(display_name: str, target_path: str) -> str | None:
        """Uses lsappinfo (no Automation TCC needed) to map an app name/path to its running bundleID."""
        try:
            out = subprocess.check_output(["lsappinfo", "list"], text=True, timeout=2.5)
        except Exception:
            return None

        needle = display_name.lower()
        target_app = Path(target_path).name.lower() if target_path.startswith("/") else f"{needle}.app"
        for m in _LS_APP_BLOCK_RE.finditer(out):
            proc_name = m.group(1).lstrip("\u200e\u200f").strip().lower()
            block = m.group(2)
            bid_m = re.search(r'bundleID="([^"]+)"', block)
            bpath_m = re.search(r'bundle path="([^"]+)"', block)
            if not bid_m:
                continue
            bpath = bpath_m.group(1).lower() if bpath_m else ""
            if proc_name == needle or (bpath and Path(bpath).name == target_app):
                return bid_m.group(1)
        return None

    def close(self, app_id: str) -> tuple[bool, str]:
        display_name, target = self.resolve(app_id)
        if not display_name:
            return False, "Please specify the app name you would like to close."

        bundle_id = self._find_running_bundle_id(display_name, target)
        if bundle_id:
            try:
                res = subprocess.run(
                    ["osascript", "-e", f'tell application id "{_escape_applescript(bundle_id)}" to quit'],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if res.returncode == 0:
                    return True, f"Closed {display_name}."
            except Exception:
                pass

        # Fallback via System Events (escaped & bounded by timeout)
        safe_name = _escape_applescript(display_name)
        script = (
            'tell application "System Events"\n'
            f'  if (exists (processes where name is "{safe_name}")) then\n'
            f'    tell application "{safe_name}" to quit\n'
            '    return "closed"\n'
            '  else\n'
            '    return "not_running"\n'
            '  end if\n'
            'end tell'
        )
        try:
            out = subprocess.check_output(["osascript", "-e", script], text=True, stderr=subprocess.DEVNULL, timeout=3.0).strip()
            if out == "closed":
                return True, f"Closed {display_name}."
        except Exception:
            pass
        return False, f"{display_name} is not currently running."

    def list_installed_apps(self) -> list[str]:
        """Returns sorted display names of discovered applications on the system."""
        self.refresh()
        names = sorted(set(Path(p).stem for p in self._installed_apps.values()))
        clean = [n for n in names if not n.startswith(".") and not n.endswith("Helper") and not n.endswith("Daemon")]
        return clean if clean else names

    def is_app_installed(self, app_name: str) -> bool:
        """Checks if a given app or alias is installed on the machine."""
        norm = app_name.strip().lower()
        if not norm:
            return False
        if norm in COMMON_ALIASES:
            return True
        return self._find_installed_match(norm) is not None
