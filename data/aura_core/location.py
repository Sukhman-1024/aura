from __future__ import annotations
import json
import logging
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 3600  # 1 hour cache


class LocationService:
    """High-accuracy multi-tier location service: GPS/Wi-Fi > High-precision IP > ISP fallback."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else None
        self._cache: dict | None = None
        self._last_fetched: float = 0
        self._lock = threading.Lock()

        # Load disk cache if available
        self._load_disk_cache()

        # Kick off background thread to fetch accurate location without delaying startup
        threading.Thread(target=self._initial_fetch, name="AURA-Location", daemon=True).start()

    def _initial_fetch(self):
        """Fetches fresh location in background without delaying startup."""
        try:
            if self._cache and self._cache.get("source") in ("gps_precise", "user_defined"):
                log.info("Preserving high-precision location: %s", self._cache.get("city"))
                return
            self.get_location(force=False)
        except Exception as exc:
            log.debug("Background location fetch error: %s", exc)

    def _get_system_timezone(self) -> str:
        """Reads macOS system timezone offline."""
        try:
            target = os.path.realpath("/etc/localtime")
            parts = target.split("/zoneinfo/")
            if len(parts) > 1:
                return parts[1]
        except Exception:
            pass
        return time.tzname[0] if time.tzname else "Asia/Kolkata"

    def _load_disk_cache(self):
        if not self.data_dir:
            return
        cache_path = self.data_dir / "location_cache.json"
        if cache_path.exists():
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._cache = data.get("location")
                    self._last_fetched = data.get("timestamp", 0)
            except Exception:
                pass

    def _save_disk_cache(self, loc_data: dict):
        if not self.data_dir:
            return
        cache_path = self.data_dir / "location_cache.json"
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump({"timestamp": time.time(), "location": loc_data}, f, ensure_ascii=False)
        except Exception:
            pass

    def update_from_coordinates(self, lat: float, lon: float, accuracy: float | None = None) -> dict:
        """Reverse geocodes exact coordinates from browser GPS/Wi-Fi into pinpoint locality."""
        with self._lock:
            c = self._cache
            if (
                c
                and c.get("source") == "gps_precise"
                and c.get("lat") is not None
                and c.get("lon") is not None
                and (time.time() - self._last_fetched) < CACHE_TTL_SECONDS
                and abs(float(c["lat"]) - lat) < 0.008
                and abs(float(c["lon"]) - lon) < 0.008
            ):
                return c
        try:
            url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json"
            req = urllib.request.Request(url, headers={"User-Agent": "AURA-Assistant/2.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                addr = data.get("address", {})
                city = (
                    addr.get("city")
                    or addr.get("town")
                    or addr.get("village")
                    or addr.get("municipality")
                    or addr.get("suburb")
                    or addr.get("state_district")
                    or addr.get("county")
                    or addr.get("state")
                    or f"Lat {lat:.3f}, Lon {lon:.3f}"
                )
                district = addr.get("state_district") or addr.get("county") or addr.get("district") or ""
                region = addr.get("state") or ""
                country = addr.get("country") or ""
                postal = addr.get("postcode") or ""
                loc = {
                    "city": city.strip(),
                    "district": district.strip(),
                    "region": region.strip(),
                    "country": country.strip(),
                    "postal": postal.strip(),
                    "lat": lat,
                    "lon": lon,
                    "accuracy": accuracy,
                    "timezone": self._get_system_timezone(),
                    "source": "gps_precise",
                }
                with self._lock:
                    self._cache = loc
                    self._last_fetched = time.time()
                    self._save_disk_cache(loc)
                log.info("Pinpoint location updated via GPS/Wi-Fi: %s, %s (Postal: %s)", city, region, postal)
                return loc
        except Exception as exc:
            log.debug("Reverse geocode failed: %s", exc)

        loc = {
            "city": f"Lat {lat:.3f}, Lon {lon:.3f}",
            "region": "",
            "country": "",
            "lat": lat,
            "lon": lon,
            "accuracy": accuracy,
            "timezone": self._get_system_timezone(),
            "source": "gps_coords",
        }
        with self._lock:
            self._cache = loc
            self._last_fetched = time.time()
            self._save_disk_cache(loc)
        return loc

    def set_manual_location(self, city: str, district: str = "", region: str = "", country: str = "") -> dict:
        """Allows user to explicitly set their exact location without assuming a hardcoded state/country."""
        raw_parts = [p.strip() for p in city.split(",") if p.strip()]
        city_name = raw_parts[0].title() if raw_parts else city.strip().title()
        if not region and len(raw_parts) >= 2:
            if len(raw_parts) == 2:
                country = country or raw_parts[1].title()
            else:
                region = raw_parts[1].title()
                country = country or raw_parts[2].title()

        loc = {
            "city": city_name,
            "district": district.strip().title() if district else "",
            "region": region.strip().title() if region else "",
            "country": country.strip().title() if country else "",
            "timezone": self._get_system_timezone(),
            "source": "user_defined",
        }
        with self._lock:
            self._cache = loc
            self._last_fetched = time.time()
            self._save_disk_cache(loc)
        log.info("Location manually set by user: %s, %s", loc["city"], loc["region"])
        return loc

    def _fetch_precise_ip(self) -> dict | None:
        """Queries high-precision IP geolocation services that pinpoint the exact town/district."""
        # 1. Try ipwho.is (Pinpoint town & postal code accuracy in India)
        try:
            req = urllib.request.Request("https://ipwho.is/", headers={"User-Agent": "AURA/2.0"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("success"):
                    return {
                        "city": data.get("city", "").strip(),
                        "region": data.get("region", "").strip(),
                        "country": data.get("country", "").strip(),
                        "postal": data.get("postal", "").strip(),
                        "lat": data.get("latitude"),
                        "lon": data.get("longitude"),
                        "timezone": data.get("timezone", {}).get("id", self._get_system_timezone()),
                        "source": "ip_precision",
                    }
        except Exception as exc:
            log.debug("ipwho.is lookup failed: %s", exc)

        # 2. Try ipapi.co
        try:
            req = urllib.request.Request("https://ipapi.co/json/", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("city"):
                    return {
                        "city": data.get("city", "").strip(),
                        "region": data.get("region", "").strip(),
                        "country": data.get("country_name", "").strip(),
                        "postal": data.get("postal", "").strip(),
                        "lat": data.get("latitude"),
                        "lon": data.get("longitude"),
                        "timezone": data.get("timezone", self._get_system_timezone()),
                        "source": "ip_precision",
                    }
        except Exception as exc:
            log.debug("ipapi.co lookup failed: %s", exc)

        # 3. Fallback: ip-api.com
        try:
            req = urllib.request.Request(
                "http://ip-api.com/json/?fields=status,country,regionName,city,lat,lon,timezone",
                headers={"User-Agent": "AURA/2.0"},
            )
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("status") == "success":
                    return {
                        "city": data.get("city", "").strip(),
                        "region": data.get("regionName", "").strip(),
                        "country": data.get("country", "").strip(),
                        "lat": data.get("lat"),
                        "lon": data.get("lon"),
                        "timezone": data.get("timezone", self._get_system_timezone()),
                        "source": "network_isp",
                    }
        except Exception as exc:
            log.debug("ip-api.com lookup failed: %s", exc)

        return None

    def get_location(self, force: bool = False) -> dict:
        """Returns location data dict. Uses in-memory/disk cache if valid."""
        now = time.time()
        with self._lock:
            # If user manually defined or GPS coordinates obtained, preserve it permanently
            if not force and self._cache and self._cache.get("source") in ("gps_precise", "user_defined"):
                return self._cache
            # Otherwise use cache if within TTL
            if not force and self._cache and (now - self._last_fetched < CACHE_TTL_SECONDS):
                return self._cache

        loc = self._fetch_precise_ip()

        if not loc:
            sys_tz = self._get_system_timezone()
            tz_city = sys_tz.split("/")[-1].replace("_", " ") if "/" in sys_tz else sys_tz
            loc = {
                "city": tz_city,
                "district": "",
                "region": "",
                "country": "",
                "lat": None,
                "lon": None,
                "timezone": sys_tz,
                "source": "system_timezone",
            }

        with self._lock:
            self._cache = loc
            self._last_fetched = now
            self._save_disk_cache(loc)

        return loc

    def get_location_summary(self) -> str:
        """Returns human-readable location string like 'Chennai, Tamil Nadu, India'."""
        loc = self.get_location()
        city = loc.get("city")
        dist = loc.get("district")
        region = loc.get("region")
        country = loc.get("country")
        parts = [city] if city else []
        if dist and dist.lower() != (city or "").lower():
            parts.append(f"District {dist}")
        if region:
            parts.append(region)
        if country:
            parts.append(country)
        return ", ".join(parts) if parts else "Unknown"

    def get_response_message(self) -> str:
        """Returns natural phrasing for user questions."""
        loc = self.get_location()
        city = loc.get("city")
        dist = loc.get("district")
        region = loc.get("region")
        country = loc.get("country")
        postal = loc.get("postal")
        tz = loc.get("timezone")

        post_str = f" (Postal: {postal})" if postal else ""
        dist_str = f", District {dist}" if dist and dist.lower() != (city or "").lower() else ""
        if city and region and country:
            return f"You are currently in {city}{dist_str}, {region}, {country}{post_str} (Timezone: {tz})."
        elif city and country:
            return f"You are currently in {city}{dist_str}, {country}{post_str} (Timezone: {tz})."
        elif city:
            return f"You are currently in {city}{dist_str}{post_str} (Timezone: {tz})."
        return f"Your system location is set to the {tz} timezone."
