from __future__ import annotations
from datetime import datetime
import logging
from pathlib import Path
import plistlib
import re
import subprocess
import urllib.parse
import webbrowser

from aura_core.models import ActionResult

log = logging.getLogger(__name__)

_SHORTCUT_URLS = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "youtube_music": "https://music.youtube.com",
    "youtube music": "https://music.youtube.com",
    "researchgate": "https://www.researchgate.net",
    "research gate": "https://www.researchgate.net",
    "searchgate": "https://www.researchgate.net",
    "scopus": "https://www.scopus.com",
    "scholar": "https://scholar.google.com",
    "google scholar": "https://scholar.google.com",
    "arxiv": "https://arxiv.org",
    "ieee": "https://ieeexplore.ieee.org",
    "canva": "https://www.canva.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "google_drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "netflix": "https://www.netflix.com",
    "linkedin": "https://www.linkedin.com",
    "wikipedia": "https://www.wikipedia.org",
    "stackoverflow": "https://stackoverflow.com",
    "amazon": "https://www.amazon.com",
    "maps": "https://maps.google.com",
    "calendar": "https://calendar.google.com",
}


class MacHandlers:
    """macOS native action handlers for A.U.R.A. 2.0."""

    def __init__(self, launcher, reminders, timers, pomodoros, location_service=None):
        self.launcher = launcher
        self.reminders = reminders
        self.timers = timers
        self.pomodoros = pomodoros
        self.location_service = location_service
        self._wifi_device: str | None = None
        self._theme_cache: tuple[int, str] | None = None
        self._global_prefs_path = Path.home() / "Library" / "Preferences" / ".GlobalPreferences.plist"

    def _get_wifi_device(self) -> str:
        """Detects the macOS Wi-Fi BSD device name (e.g., en0, en1) dynamically."""
        if self._wifi_device:
            return self._wifi_device
        try:
            out = subprocess.check_output(["networksetup", "-listallhardwareports"], text=True, timeout=2.0)
            m = re.search(r"Hardware Port:\s*Wi-Fi\s*\n\s*Device:\s*(\S+)", out, re.IGNORECASE)
            if m:
                self._wifi_device = m.group(1).strip()
                return self._wifi_device
        except Exception:
            pass
        self._wifi_device = "en0"
        return self._wifi_device

    # --- Applications ---
    def open_app(self, app_id: str) -> ActionResult:
        ok, msg = self.launcher.launch(app_id)
        return ActionResult(ok, msg)

    def get_installed_apps(self) -> ActionResult:
        apps = self.launcher.list_installed_apps()
        prominent = ("WhatsApp", "Google Chrome", "Spotify", "Visual Studio Code", "Safari", "Telegram", "Slack", "Discord", "Notes", "Calculator", "Calendar", "Terminal", "System Settings")
        found_prominent = [p for p in prominent if any(p.lower() in a.lower() for a in apps)]
        other_apps = [a for a in apps if not any(p.lower() in a.lower() for p in prominent)]
        sample = ", ".join((found_prominent + other_apps)[:12])
        return ActionResult(
            True,
            f"You have {len(apps)} applications installed on your computer, including: {sample}, and more.",
            {"total": len(apps), "apps": apps},
        )

    # --- Web & Search ---
    def open_url(self, url: str) -> ActionResult:
        if not (url.startswith("http://") or url.startswith("https://")):
            url = "https://" + url
        webbrowser.open(url)
        return ActionResult(True, f"Opening {url} in your browser.")

    def search_web(self, query: str) -> ActionResult:
        webbrowser.open(f"https://www.google.com/search?q={urllib.parse.quote(query)}")
        return ActionResult(True, f"Searching Google for: '{query}'")

    def search_youtube(self, query: str) -> ActionResult:
        webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}")
        return ActionResult(True, f"Searching YouTube for: '{query}'")

    def open_shortcut(self, name: str) -> ActionResult:
        clean_name = name.lower().strip()
        url = _SHORTCUT_URLS.get(clean_name, f"https://www.{clean_name}.com" if "." not in clean_name else f"https://{clean_name}")
        webbrowser.open(url)
        return ActionResult(True, f"Opening {clean_name.title()} in your browser.")

    # --- System Audio Control ---
    def get_volume(self) -> int:
        try:
            out = subprocess.check_output(
                ["osascript", "-e", "output volume of (get volume settings)"],
                text=True,
                timeout=2.0,
            )
            return int(out.strip())
        except Exception:
            return 50

    def set_volume(self, level: int) -> ActionResult:
        clamped = max(0, min(100, int(level)))
        try:
            subprocess.run(
                ["osascript", "-e", f"set volume output volume {clamped}"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            return ActionResult(True, f"System volume set to {clamped}%.", {"volume": clamped})
        except Exception as exc:
            return ActionResult(False, f"Could not set volume: {exc}")

    def volume_up(self) -> ActionResult:
        return self.set_volume(min(100, self.get_volume() + 10))

    def volume_down(self) -> ActionResult:
        return self.set_volume(max(0, self.get_volume() - 10))

    def volume_mute(self) -> ActionResult:
        try:
            subprocess.run(
                ["osascript", "-e", "set volume output muted (not (output muted of (get volume settings)))"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            return ActionResult(True, "Toggled audio mute.")
        except Exception as exc:
            return ActionResult(False, f"Could not mute audio: {exc}")

    # --- Media Playback ---
    def toggle_spotify(self) -> ActionResult:
        script = (
            'tell application "System Events"\n'
            'if (exists process "Spotify") then\n'
            'tell application "Spotify" to playpause\nreturn "Toggled Spotify playback."\n'
            'else\ntell application "Music" to playpause\nreturn "Toggled Apple Music playback."\nend if\n'
            'end tell'
        )
        try:
            out = subprocess.check_output(["osascript", "-e", script], text=True, timeout=2.5)
            return ActionResult(True, out.strip())
        except Exception:
            subprocess.Popen(
                ["osascript", "-e", 'tell application "System Events" to key code 16 using {command down, shift down}'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return ActionResult(True, "Toggled media playback.")

    def media_next(self) -> ActionResult:
        return self._media_step("next track", "Skipped to next track")

    def media_previous(self) -> ActionResult:
        return self._media_step("previous track", "Rewound to previous track")

    def _media_step(self, cmd: str, verb: str) -> ActionResult:
        script = (
            f'tell application "System Events"\n'
            f'if (exists process "Spotify") then\ntell application "Spotify" to {cmd}\nreturn "{verb} on Spotify."\n'
            f'else if (exists process "Music") then\ntell application "Music" to {cmd}\nreturn "{verb} on Music."\n'
            f'else\nreturn "No active media player found."\nend if\nend tell'
        )
        try:
            out = subprocess.check_output(["osascript", "-e", script], text=True, timeout=2.5)
            return ActionResult(True, out.strip())
        except Exception as exc:
            return ActionResult(False, f"Media command failed: {exc}")

    # --- System Utilities ---
    def empty_trash(self) -> ActionResult:
        try:
            subprocess.run(
                ["osascript", "-e", 'try\ntell application "Finder" to empty trash\nend try'],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5.0,
            )
            return ActionResult(True, "Recycle bin / Trash has been emptied.")
        except Exception as exc:
            return ActionResult(False, f"Could not empty trash: {exc}")

    def take_screenshot(self) -> ActionResult:
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = Path.home() / "Desktop" / f"Screenshot_{timestamp}.png"
            res = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, text=True, timeout=5.0)
            if res.returncode == 0 and path.exists():
                return ActionResult(True, f"Screenshot saved to your Desktop as Screenshot_{timestamp}.png.", {"path": str(path)})
            subprocess.Popen(["screencapture", "-i", str(path)])
            return ActionResult(True, "Screenshot tool activated. Select the area on your screen to capture.")
        except Exception as exc:
            return ActionResult(False, f"Could not take screenshot: {exc}")

    def get_battery(self) -> ActionResult:
        try:
            out = subprocess.check_output(["pmset", "-g", "batt"], text=True, timeout=2.0)
            m = re.search(r"(\d+)%;\s*([^;]+)(?:;\s*([^;\n]+))?", out)
            if m:
                pct, state = m.group(1), m.group(2).strip()
                rem = m.group(3).strip() if m.group(3) else ""
                rem_time = rem.split()[0] if rem and "remaining" in rem else ""
                rem_info = f", {rem_time} remaining" if rem_time and rem_time != "0:00" else ""
                return ActionResult(True, f"Battery is currently at {pct}% ({state}{rem_info}).", {"percent": int(pct), "state": state})
            return ActionResult(True, f"Battery status: {out.strip()}")
        except Exception as exc:
            return ActionResult(False, f"Could not check battery: {exc}")

    def lock_pc(self) -> ActionResult:
        try:
            res = subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to keystroke "q" using {control down, command down}'],
                capture_output=True,
                text=True,
                timeout=2.5,
            )
            if res.returncode == 0:
                return ActionResult(True, "Screen locked.")
        except Exception:
            pass
        try:
            subprocess.run(["pmset", "displaysleepnow"], check=True, timeout=2.0)
            return ActionResult(True, "Display put to sleep (enable 'Require password immediately' in System Settings > Lock Screen for auto-lock).")
        except Exception as exc:
            return ActionResult(False, f"Could not lock screen: {exc}")

    def sleep_pc(self) -> ActionResult:
        try:
            subprocess.Popen(["osascript", "-e", 'tell application "System Events" to sleep'])
            return ActionResult(True, "Putting the computer to sleep.")
        except Exception as exc:
            return ActionResult(False, f"Could not sleep: {exc}")

    # --- Connectivity (Bluetooth & Wi-Fi) ---
    def get_bluetooth(self) -> ActionResult:
        try:
            res = subprocess.run(["blueutil", "-p"], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0 and res.stdout.strip() in ("0", "1"):
                is_on = res.stdout.strip() == "1"
                status_str = "On" if is_on else "Off"
                return ActionResult(True, f"Bluetooth is currently turned {status_str}.", {"state": status_str.lower()})
        except Exception:
            pass
        try:
            out = subprocess.check_output(["system_profiler", "SPBluetoothDataType"], text=True, stderr=subprocess.DEVNULL, timeout=5.0)
            is_on = "State: On" in out or "Bluetooth Power: On" in out
            status_str = "On" if is_on else "Off"
            return ActionResult(True, f"Bluetooth is currently turned {status_str}.", {"state": status_str.lower()})
        except Exception as exc:
            return ActionResult(False, f"Could not determine Bluetooth status: {exc}")

    def set_bluetooth(self, enabled: bool) -> ActionResult:
        target_str = "on" if enabled else "off"
        try:
            res = subprocess.run(["blueutil", "-p", "1" if enabled else "0"], capture_output=True, text=True, timeout=2.5)
            if res.returncode == 0:
                return ActionResult(True, f"Bluetooth turned {target_str}.", {"state": target_str})
        except Exception:
            pass

        try:
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.Bluetooth"])
            return ActionResult(
                True,
                f"Opened Bluetooth settings so you can switch Bluetooth {target_str} (direct toggle requires 'blueutil' on macOS).",
                {"state": target_str},
            )
        except Exception as exc:
            return ActionResult(False, f"Could not open Bluetooth settings: {exc}")

    def toggle_bluetooth(self) -> ActionResult:
        cur = self.get_bluetooth()
        is_on = cur.data.get("state") == "on" if cur.data else True
        return self.set_bluetooth(not is_on)

    def get_wifi(self) -> ActionResult:
        try:
            dev = self._get_wifi_device()
            out = subprocess.check_output(["networksetup", "-getairportpower", dev], text=True, timeout=2.0)
            is_on = "On" in out
            status_str = "On" if is_on else "Off"
            return ActionResult(True, f"Wi-Fi is currently turned {status_str}.", {"state": status_str.lower(), "device": dev})
        except Exception as exc:
            return ActionResult(False, f"Could not check Wi-Fi status: {exc}")

    def set_wifi(self, enabled: bool) -> ActionResult:
        target_str = "on" if enabled else "off"
        try:
            dev = self._get_wifi_device()
            subprocess.run(["networksetup", "-setairportpower", dev, target_str], check=True, timeout=2.5)
            return ActionResult(True, f"Wi-Fi turned {target_str}.", {"state": target_str, "device": dev})
        except Exception as exc:
            return ActionResult(False, f"Could not turn Wi-Fi {target_str}: {exc}")

    def toggle_wifi(self) -> ActionResult:
        cur = self.get_wifi()
        is_on = cur.data.get("state") == "on" if cur.data else True
        return self.set_wifi(not is_on)

    # --- Folders & Location ---
    def open_known_folder(self, folder: str) -> ActionResult:
        home = Path.home()
        folder_map = {
            "documents": home / "Documents",
            "downloads": home / "Downloads",
            "desktop": home / "Desktop",
            "home": home,
            "pictures": home / "Pictures",
            "music": home / "Music",
        }
        target = folder_map.get(folder.lower())
        if not target or not target.exists():
            return ActionResult(False, f"Folder '{folder}' not found.")
        subprocess.Popen(["open", str(target)])
        return ActionResult(True, f"Opened your {folder.title()} folder in Finder.")

    def get_location(self) -> ActionResult:
        if self.location_service:
            return ActionResult(True, self.location_service.get_response_message(), self.location_service.get_location())
        return ActionResult(True, "Location service is offline.")

    # --- macOS System Appearance (Dark / Light Mode) ---
    def get_system_theme(self, fresh: bool = False) -> str:
        """Returns macOS appearance ('dark' or 'light') with near-zero mtime-cached overhead."""
        try:
            mtime = self._global_prefs_path.stat().st_mtime_ns
            if not fresh and self._theme_cache and self._theme_cache[0] == mtime:
                return self._theme_cache[1]
            data = plistlib.loads(self._global_prefs_path.read_bytes())
            theme = "dark" if str(data.get("AppleInterfaceStyle", "")).lower() == "dark" else "light"
            self._theme_cache = (mtime, theme)
            return theme
        except Exception:
            pass

        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            return "dark" if res.returncode == 0 and "dark" in res.stdout.lower() else "light"
        except Exception:
            return "dark"

    def get_appearance(self) -> ActionResult:
        """Checks current macOS appearance via defaults/plist and syncs AURA's UI color."""
        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            theme = "dark" if res.returncode == 0 and "dark" in res.stdout.lower() else "light"
        except Exception:
            theme = self.get_system_theme(fresh=True)

        label = "Dark Mode" if theme == "dark" else "Light Mode"
        palette = "black dark theme" if theme == "dark" else "soft light theme"
        return ActionResult(
            True,
            f"Your Mac is currently in {label}, so I have automatically adjusted AURA to the {palette}.",
            {"theme": theme, "ui_theme": theme},
        )

    def set_appearance(self, target_mode: str, update_mac_os: bool = False) -> ActionResult:
        """Switches AURA UI theme (and optionally toggles macOS System Appearance)."""
        mode = "dark" if target_mode == "dark" else "light"
        if update_mac_os:
            flag = "true" if mode == "dark" else "false"
            try:
                subprocess.run(
                    ["osascript", "-e", f'tell application "System Events" to tell appearance preferences to set dark mode to {flag}'],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.5,
                )
            except Exception as exc:
                log.debug("macOS appearance toggle skipped: %s", exc)

        label = "Dark Mode" if mode == "dark" else "Light Mode"
        color_desc = "dark" if mode == "dark" else "soft light"
        return ActionResult(
            True,
            f"Switched to {label} ({color_desc} theme).",
            {"theme": mode, "ui_theme": mode},
        )
