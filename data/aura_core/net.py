from __future__ import annotations
import logging
from pathlib import Path
import ssl
import subprocess
import urllib.request

log = logging.getLogger(__name__)

_CURL_BIN = Path("/usr/bin/curl")


def _ssl_context() -> ssl.SSLContext | None:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        try:
            return ssl.create_default_context()
        except Exception:
            return None


def http_get_bytes(url: str, headers: dict[str, str] | None = None, timeout: float = 6.0) -> bytes:
    """Fetches URL via urllib (certifi/SSL), falling back to macOS curl for Keychain CA & proxy resilience."""
    hdrs = dict(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    ctx = _ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read()
    except Exception as url_exc:
        if _CURL_BIN.is_file():
            cmd = [
                str(_CURL_BIN),
                "-fsSL",
                "--connect-timeout",
                str(min(max(2, int(timeout)), 4)),
                "--max-time",
                str(max(2, int(timeout))),
            ]
            for k, v in hdrs.items():
                cmd.extend(["-H", f"{k}: {v}"])
            cmd.append(url)
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=float(timeout) + 2.0, check=False)
                if proc.returncode == 0 and proc.stdout:
                    return proc.stdout
            except Exception as curl_exc:
                log.debug("curl fallback failed for %s: %s", url, curl_exc)
        raise url_exc
