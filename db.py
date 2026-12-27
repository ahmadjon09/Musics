"""Persistent key-value storage for the Musics bot — SQLite only.

All bot data (search/media/file_id caches, settings, user languages, the
SoundCloud client_id) lives in **one SQLite file**. On the Hugging Face
Space that file sits on the **HF Bucket** mounted at ``/data``
(``hf://buckets/ahmadjon09/musik-bot`` → ``/data/musics/cache.db``), so
it survives restarts and rebuilds; locally it is just ``./cache.db``
(or ``$DB_FILE``). See ``_default_db_file`` in app.py.

Neon PostgreSQL support was removed (2026-12): there is exactly one
backend now — :class:`SQLiteStore` (schema auto-created on first use).

TTL semantics: a read with ``ttl=None`` never expires; otherwise the
entry is valid while ``0 <= now - created_at < ttl``. A background
thread purges entries older than ``max_age`` (default 30 days) so the
database cannot grow without bound.
"""

import json
import logging
import os
import sqlite3
import threading
import time

log = logging.getLogger("musics.db")

SCHEMA_VERSION = 2
DEFAULT_MAX_AGE = 30 * 24 * 60 * 60  # hard retention cap: 30 days

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kv_created ON kv(created_at);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

def read_legacy_json(path):
    """Read the pre-SQLite cache format ``{key: {"v": value, "t": timestamp}}``.

    One damaged entry must not break the whole migration, so invalid entries
    are skipped instead of raising.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("Cache must be an object")
    return {
        key: item for key, item in data.items()
        if isinstance(item, dict) and "v" in item
        and isinstance(item.get("t"), (int, float)) and not isinstance(item.get("t"), bool)
    }


class SQLiteStore:
    """Thread-safe persistent key-value store (one connection, WAL mode).

    ``backend = "sqlite"``. All cache families (search/media/file_id/…) live
    in the single ``kv`` table, distinguished by key prefix.
    """

    backend = "sqlite"

    def __init__(self, path, max_age=DEFAULT_MAX_AGE, purge_interval=3600):
        self.path = os.path.abspath(path)
        self.max_age = max_age
        self._lock = threading.RLock()
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        # The HF Bucket mount (/data) is object-storage-backed FUSE:
        # WAL's shared-memory (-shm/-wal) dance is unreliable there, so
        # use the classic rollback journal on bucket paths, WAL locally.
        self.on_bucket = self.path.startswith("/data/")
        journal = "DELETE" if self.on_bucket else "WAL"
        self._conn.execute(f"PRAGMA journal_mode={journal}")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=10000")
        with self._lock, self._conn:
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),))
        self._stop = threading.Event()
        self._purge_interval = purge_interval
        self._purge_thread = threading.Thread(target=self._purge_loop, daemon=True, name="db-purge")
        self._purge_thread.start()

    # ---------- reads ----------

    def get(self, key, ttl=None):
        """Return the value for `key`, or None if missing / expired.

        `ttl=None` means "never expires" (same semantics as the old JSON cache).
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT value, created_at FROM kv WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        value_text, created_at = row
        if ttl is not None and not 0 <= time.time() - created_at < ttl:
            return None
        try:
            return json.loads(value_text)
        except ValueError:
            return None

    def count(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0]

    # ---------- writes ----------

    def set(self, key, value):
        self.set_many({key: value})

    def set_many(self, values):
        """Persist a batch in one transaction; unserializable values are skipped
        (and logged) instead of poisoning the whole batch."""
        if not values:
            return
        now = time.time()
        rows = []
        for key, value in values.items():
            try:
                text = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError) as e:
                log.warning("Failed to serialize cache entry %r: %s", key, e)
                continue
            rows.append((key, text, now))
        if not rows:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO kv(key, value, created_at) VALUES (?, ?, ?)", rows)

    def import_rows(self, rows):
        """Insert raw (key, json_text, created_at) rows — used by the legacy migration."""
        if not rows:
            return 0
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR IGNORE INTO kv(key, value, created_at) VALUES (?, ?, ?)", rows)
            return len(rows)

    def delete(self, key):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM kv WHERE key = ?", (key,))

    # ---------- meta (never purged by the retention sweep) ----------

    def get_meta(self, key):
        """Value from the meta table (settings that must outlive the 30-day
        kv purge — e.g. the extra-bots registry), or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except ValueError:
            return None

    def set_meta(self, key, value):
        """Persist a meta value (JSON). Unserializable values are skipped."""
        try:
            text = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            log.warning("Failed to serialize meta entry %r: %s", key, e)
            return
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, text))

    def delete_meta(self, key):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM meta WHERE key = ?", (key,))

    def keys_with_prefix(self, prefix):
        with self._lock:
            rows = self._conn.execute(
                "SELECT key FROM kv WHERE key LIKE ?", (prefix + "%",)).fetchall()
        return [r[0] for r in rows]

    def delete_prefixes(self, prefixes):
        """Delete every entry whose key starts with one of `prefixes`. Returns the count."""
        keys = []
        for p in prefixes:
            keys.extend(self.keys_with_prefix(p))
        if not keys:
            return 0
        with self._lock, self._conn:
            self._conn.executemany("DELETE FROM kv WHERE key = ?", [(k,) for k in keys])
        return len(keys)

    def delete_all(self):
        """Delete every KV entry (not meta). Returns the count."""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM kv")
            return cur.rowcount

    # ---------- maintenance ----------

    def purge_expired(self, max_age=None):
        """Delete entries older than `max_age` seconds; returns the number removed."""
        cutoff = time.time() - (max_age if max_age is not None else self.max_age)
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM kv WHERE created_at < ?", (cutoff,))
            return cur.rowcount

    def _purge_loop(self):
        while not self._stop.wait(self._purge_interval):
            try:
                removed = self.purge_expired()
            except sqlite3.Error as e:
                log.warning("cache purge failed: %s", e)
                continue
            if removed:
                log.info("Purged %d cache entries older than the retention cap", removed)

    def close(self):
        self._stop.set()
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


def open_store(sqlite_path, max_age=DEFAULT_MAX_AGE, purge_interval=3600):
    """Open the SQLite cache at ``sqlite_path`` (schema auto-created).

    ``sqlite_path`` is resolved by app.py's ``_default_db_file``:
    ``$DB_FILE`` if set, else ``/data/musics/cache.db`` when the HF
    Bucket mount exists, else ``./cache.db``.
    """
    store = SQLiteStore(sqlite_path, max_age=max_age, purge_interval=purge_interval)
    where = "HF Bucket mount" if store.on_bucket else "local disk"
    log.info("Storage backend: sqlite on %s at %s", where, store.path)
    return store

def migrate_legacy_json(path, store):
    """One-time import of the old ``cache.json`` into SQLite. Returns the row count."""
    try:
        data = read_legacy_json(path)
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, TypeError) as e:
        log.warning("Legacy cache unreadable, skipping migration: %s", e)
        return 0
    if not data:
        return 0
    now = time.time()
    rows = []
    for key, item in data.items():
        try:
            text = json.dumps(item["v"], ensure_ascii=False)
        except (TypeError, ValueError):
            continue  # skip unserializable legacy entries
        rows.append((key, text, float(item["t"] if item.get("t") else now)))
    return store.import_rows(rows)
