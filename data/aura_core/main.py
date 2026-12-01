from __future__ import annotations
import hashlib
import logging
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import webbrowser

from aura_core.apps_mac import MacAppLauncher as AppLauncher
from aura_core.handlers_mac import MacHandlers as Handlers
from aura_core.speech_mac import MacSpeechOutput as SpeechOutput
from aura_core.engine import AuraEngine
from aura_core.server import AuraRequestHandler, ThreadingHTTPServer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("AURA-Core")


def find_free_port(start_port: int = 2872) -> int:
    port = start_port
    while port < 3000:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
        port += 1
    return start_port


def open_desktop_window(url: str):
    """Launches the dedicated standalone desktop window for A.U.R.A. on macOS."""
    time.sleep(0.4)

    chrome_path = Path("/Applications/Google Chrome.app")
    edge_path = Path("/Applications/Microsoft Edge.app")

    if chrome_path.exists():
        try:
            subprocess.Popen([
                "open", "-na", "Google Chrome", "--args",
                f"--app={url}",
                "--window-size=1080,780",
                "--window-position=200,100",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass

    if edge_path.exists():
        try:
            subprocess.Popen([
                "open", "-na", "Microsoft Edge", "--args",
                f"--app={url}",
                "--window-size=1080,780",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass

    webbrowser.open(url)


def resolve_paths() -> tuple[Path, Path]:
    """Resolves data_dir and ui_dir for macOS."""
    current_dir = Path(__file__).resolve().parent  # aura_core
    candidates = [
        current_dir.parent,
        current_dir.parent / "data",
        current_dir.parent.parent / "data",
        Path.cwd(),
        Path.cwd() / "data",
    ]

    for candidate in candidates:
        if candidate.is_dir() and (candidate / "ui" / "index.html").is_file():
            data_dir = candidate.resolve()
            ui_dir = (candidate / "ui").resolve()
            log.info("Discovered valid data_dir=%s, ui_dir=%s", data_dir, ui_dir)
            return data_dir, ui_dir

    fallback_data = current_dir.parent.resolve()
    fallback_ui = (fallback_data / "ui").resolve()
    log.warning("Explicit ui/index.html not matched in candidates. Using fallback: %s", fallback_ui)
    return fallback_data, fallback_ui


def is_external_or_removable(path: Path) -> bool:
    """Detects USB pendrives, external SSDs, or read-only volumes so AURA locks & isolates SQLite/binaries."""
    if os.environ.get("AURA_PORTABLE") == "1":
        return True
    try:
        if not os.access(path, os.W_OK):
            return True
    except OSError:
        return True
    try:
        df_out = subprocess.check_output(["df", "-P", str(path)], text=True, timeout=2.0)
        lines = [ln for ln in df_out.splitlines() if ln.strip()]
        if len(lines) >= 2:
            mount_pt = lines[-1].split(None, 5)[-1].strip()
            info_out = subprocess.check_output(["diskutil", "info", mount_pt], text=True, stderr=subprocess.DEVNULL, timeout=2.5)
            for marker in ("Device Location:           External", "Removable Media:           Removable", "Protocol:                  USB"):
                if marker in info_out:
                    return True
            if "Device Location:" in info_out and "External" in info_out.split("Device Location:")[1].splitlines()[0]:
                return True
            if "Removable Media:" in info_out and "Removable" in info_out.split("Removable Media:")[1].splitlines()[0]:
                return True
    except Exception:
        pass
    return str(path).startswith("/Volumes/") and not str(path).startswith("/Volumes/Macintosh HD")


def _stage_portable_runtime(data_dir: Path) -> dict[str, Path]:
    """Stages runtime binaries, working DB, and location cache onto fast internal temp storage."""
    vol_key = hashlib.sha1(str(data_dir).encode("utf-8")).hexdigest()[:10]
    stage_root = Path(tempfile.gettempdir()) / f"aura_portable_{vol_key}"
    staged_bin = stage_root / "bin"
    staged_loc = stage_root / "location"
    staged_bin.mkdir(parents=True, exist_ok=True)
    staged_loc.mkdir(parents=True, exist_ok=True)

    src_bin = data_dir / "bin"
    if src_bin.is_dir():
        for src in src_bin.iterdir():
            dst = staged_bin / src.name
            try:
                if src.is_dir():
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                    continue
                if not src.is_file():
                    continue
                src_st = src.stat()
                if dst.is_file():
                    dst_st = dst.stat()
                    if dst_st.st_size == src_st.st_size and int(dst_st.st_mtime) == int(src_st.st_mtime):
                        continue
                shutil.copy2(src, dst)
            except Exception as exc:
                log.warning("Could not stage runtime file %s: %s", src.name, exc)
        for exe in ("llama-server", "aura-ocr", "AURASpeech.app/Contents/MacOS/AURASpeech"):
            p = staged_bin / exe
            if p.is_file():
                try:
                    p.chmod(0o755)
                except OSError:
                    pass

    src_loc = data_dir / "location_cache.json"
    dst_loc = staged_loc / "location_cache.json"
    if src_loc.is_file() and not dst_loc.is_file():
        try:
            shutil.copy2(src_loc, dst_loc)
        except Exception:
            pass

    return {
        "stage_root": stage_root,
        "bin_dir": staged_bin,
        "location_dir": staged_loc,
        "db_path": stage_root / "aura.sqlite3",
        "source_db_path": data_dir / "aura.sqlite3",
    }


def main():
    data_dir, ui_dir = resolve_paths()
    external_mode = is_external_or_removable(data_dir)
    staged = _stage_portable_runtime(data_dir) if external_mode else None

    if external_mode and staged is not None:
        log.info("External/removable volume detected (%s). Staging DB & binaries on host SSD (%s).", data_dir, staged["stage_root"])
        try:
            os.chdir(str(staged["stage_root"]))
        except OSError:
            pass
    else:
        log.info("Initializing A.U.R.A. 2.0 Engine for macOS...")

    httpd_holder: list[ThreadingHTTPServer] = []

    def _trigger_shutdown():
        if httpd_holder:
            log.info("Shutdown requested; stopping HTTP server...")
            threading.Thread(target=httpd_holder[0].shutdown, daemon=True).start()

    engine = AuraEngine(
        data_dir=data_dir,
        launcher=AppLauncher,
        handlers_class=Handlers,
        speech_class=SpeechOutput,
        db_path=staged["db_path"] if staged else None,
        source_db_path=staged["source_db_path"] if staged else None,
        bin_dir=staged["bin_dir"] if staged else None,
        models_dir=data_dir / "models",
        location_dir=staged["location_dir"] if staged else None,
        no_mmap=external_mode,
        on_shutdown=_trigger_shutdown,
    )

    port = find_free_port(2872)
    server_address = ("127.0.0.1", port)

    AuraRequestHandler.ui_dir = ui_dir
    AuraRequestHandler.core = engine
    AuraRequestHandler.shutdown_cb = _trigger_shutdown
    if external_mode:
        AuraRequestHandler.preload_static_files()

    httpd = ThreadingHTTPServer(server_address, AuraRequestHandler)
    httpd_holder.append(httpd)
    engine.briefing.prefetch_async()
    app_url = f"http://127.0.0.1:{port}"
    log.info("A.U.R.A. 2.0 UI running at %s", app_url)

    # Launch desktop window in background unless the native bundle launcher manages the window
    if os.environ.get("AURA_MANAGED_WINDOW") != "1":
        launcher_thread = threading.Thread(target=open_desktop_window, args=(app_url,), daemon=True)
        launcher_thread.start()

    def _request_shutdown(signum, _frame):
        log.info("Received signal %s; shutting down A.U.R.A. 2.0...", signum)
        _trigger_shutdown()

    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down A.U.R.A. 2.0...")
    finally:
        httpd.server_close()
        engine.shutdown()
        log.info("A.U.R.A. 2.0 stopped cleanly.")


if __name__ == "__main__":
    main()
