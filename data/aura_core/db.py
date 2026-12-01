from __future__ import annotations
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import sqlite3
import threading

log = logging.getLogger(__name__)


class Database:
    """Thread-safe WAL-enabled SQLite database manager with pooled per-thread connections and optional USB-safe host staging."""

    def __init__(
        self,
        db_path: Path,
        source_db_path: Path | None = None,
        sync_interval_secs: float = 45.0,
    ):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._source_path: Path | None = Path(source_db_path) if source_db_path else None
        if self._source_path and self._source_path.resolve() == self.path.resolve():
            self._source_path = None
        self._sync_interval = max(10.0, float(sync_interval_secs))
        self._sync_lock = threading.Lock()
        self._dirty = False
        self._sync_stop = threading.Event()
        self._sync_thread: threading.Thread | None = None

        self._local = threading.local()
        self._conns_lock = threading.Lock()
        self._conns: set[sqlite3.Connection] = set()

        if self._source_path is not None:
            self._stage_from_source()

        self._init_schema()

        if self._source_path is not None:
            self._sync_thread = threading.Thread(target=self._sync_loop, name="AURA-DB-Sync", daemon=True)
            self._sync_thread.start()

    def _stage_from_source(self):
        """Snapshots portable/USB database cleanly into fast host storage so unplugging never corrupts SQLite."""
        src = self._source_path
        if not src or not src.is_file():
            return
        src_conn: sqlite3.Connection | None = None
        dst_conn: sqlite3.Connection | None = None
        try:
            for side in (Path(f"{self.path}-wal"), Path(f"{self.path}-shm"), self.path):
                try:
                    side.unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                src_conn = sqlite3.connect(str(src), timeout=10)
            except sqlite3.OperationalError:
                src_conn = sqlite3.connect(f"file:{src}?immutable=1", uri=True, timeout=10)
            dst_conn = sqlite3.connect(str(self.path), timeout=10)
            src_conn.backup(dst_conn)
            log.info("Staged portable DB cleanly from %s -> %s", src, self.path)
        except Exception as exc:
            log.warning("Could not stage source DB (%s); starting fresh working copy: %s", src, exc)
        finally:
            for c in (dst_conn, src_conn):
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass

    def _get_conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA cache_size=-2000")
            self._local.conn = conn
            with self._conns_lock:
                self._conns.add(conn)
        return conn

    def _init_schema(self):
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    recurrence TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    last_triggered_at TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS timers (
                    id TEXT PRIMARY KEY,
                    label TEXT,
                    duration_seconds INTEGER NOT NULL,
                    remaining_seconds INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running'
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pomodoros (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    work_minutes INTEGER NOT NULL DEFAULT 50,
                    break_minutes INTEGER NOT NULL DEFAULT 10,
                    total_cycles INTEGER NOT NULL DEFAULT 4,
                    current_cycle INTEGER NOT NULL DEFAULT 1,
                    phase TEXT NOT NULL DEFAULT 'work',
                    started_at TEXT NOT NULL,
                    ends_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running'
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    user_text TEXT,
                    intent TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    message TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS screen_time_daily (
                    day TEXT PRIMARY KEY,
                    active_seconds INTEGER NOT NULL DEFAULT 0,
                    idle_seconds INTEGER NOT NULL DEFAULT 0,
                    switches INTEGER NOT NULL DEFAULT 0,
                    longest_streak_seconds INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS screen_time_apps (
                    day TEXT NOT NULL,
                    app_name TEXT NOT NULL,
                    seconds INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, app_name)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS screen_time_hours (
                    day TEXT NOT NULL,
                    hour INTEGER NOT NULL,
                    seconds INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, hour)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS notes_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    file_ext TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    char_count INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_chunks_fts USING fts5(
                    doc_id UNINDEXED,
                    chunk_index UNINDEXED,
                    filename,
                    content
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kv_cache (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            # High-performance indexes for zero-CPU polling
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_status_sched ON reminders(status, scheduled_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_timers_status ON timers(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_id ON activity_log(id DESC)")

            # Prune historical logs beyond latest 300 entries and screen-time older than 30 days
            conn.execute(
                "DELETE FROM activity_log WHERE id NOT IN (SELECT id FROM activity_log ORDER BY id DESC LIMIT 300)"
            )
            conn.execute(
                "DELETE FROM screen_time_daily WHERE day < date('now', '-30 days')"
            )
            conn.execute(
                "DELETE FROM screen_time_apps WHERE day < date('now', '-30 days')"
            )
            conn.execute(
                "DELETE FROM screen_time_hours WHERE day < date('now', '-30 days')"
            )

    @contextmanager
    def connect(self):
        conn = self._get_conn()
        before_changes = conn.total_changes
        try:
            yield conn
            conn.commit()
            if self._source_path is not None and conn.total_changes > before_changes:
                self._dirty = True
        except Exception:
            try:
                conn.rollback()
            except Exception:
                with self._conns_lock:
                    self._conns.discard(conn)
                self._local.conn = None
            raise

    def sync_to_source(self, force: bool = False) -> bool:
        """Atomically writes a clean single-file snapshot back to the USB drive if still mounted."""
        if self._source_path is None:
            return True
        if not force and not self._dirty:
            return True
        with self._sync_lock:
            if not force and not self._dirty:
                return True
            src_dir = self._source_path.parent
            try:
                if not src_dir.exists() or not os.access(src_dir, os.W_OK):
                    return False
            except OSError:
                return False

            tmp_target = src_dir / f".{self._source_path.name}.sync_tmp"
            work_conn: sqlite3.Connection | None = None
            usb_conn: sqlite3.Connection | None = None
            try:
                tmp_target.unlink(missing_ok=True)
                work_conn = sqlite3.connect(str(self.path), timeout=10)
                work_conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                usb_conn = sqlite3.connect(str(tmp_target), timeout=10)
                work_conn.backup(usb_conn)
                usb_conn.execute("PRAGMA journal_mode=DELETE")
                usb_conn.commit()
                usb_conn.close()
                usb_conn = None

                fd = os.open(str(tmp_target), os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

                os.replace(str(tmp_target), str(self._source_path))
                for side in (Path(f"{self._source_path}-wal"), Path(f"{self._source_path}-shm")):
                    try:
                        side.unlink(missing_ok=True)
                    except OSError:
                        pass
                self._dirty = False
                return True
            except Exception as exc:
                log.debug("Portable DB sync skipped (drive unavailable or busy): %s", exc)
                try:
                    tmp_target.unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            finally:
                for c in (usb_conn, work_conn):
                    if c is not None:
                        try:
                            c.close()
                        except Exception:
                            pass

    def _sync_loop(self):
        while not self._sync_stop.wait(self._sync_interval):
            if self._dirty:
                self.sync_to_source()

    def get_kv(self, key: str) -> str | None:
        try:
            with self.connect() as conn:
                row = conn.execute("SELECT value FROM kv_cache WHERE key = ?", (key,)).fetchone()
                return row["value"] if row else None
        except Exception:
            return None

    def set_kv(self, key: str, value: str, updated_at: str):
        try:
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO kv_cache (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, value, updated_at),
                )
        except Exception:
            pass

    def prune_activity_log(self, keep: int = 300):
        """Keeps activity_log compact without scanning on every insert."""
        try:
            with self.connect() as conn:
                conn.execute(
                    "DELETE FROM activity_log WHERE id NOT IN (SELECT id FROM activity_log ORDER BY id DESC LIMIT ?)",
                    (int(keep),),
                )
        except Exception:
            pass

    def checkpoint(self, mode: str = "PASSIVE"):
        """Checkpoints the SQLite WAL cleanly."""
        safe_mode = mode if mode in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        try:
            with self.connect() as conn:
                conn.execute(f"PRAGMA wal_checkpoint({safe_mode})")
        except Exception:
            pass

    def close_all(self):
        """Truncates WAL, closes all pooled connections, and performs final safe USB sync on shutdown."""
        self._sync_stop.set()
        if self._sync_thread and self._sync_thread.is_alive():
            self._sync_thread.join(timeout=2.0)
        self.checkpoint("TRUNCATE")
        with self._conns_lock:
            conns = list(self._conns)
            self._conns.clear()
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass
        self._local = threading.local()
        if self._source_path is not None:
            self.sync_to_source(force=True)
