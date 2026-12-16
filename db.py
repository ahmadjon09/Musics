"""Persistent key-value storage for the Musics bot.

Two interchangeable backends with the exact same API and TTL semantics:

* :class:`SQLiteStore` — the local/default cache (WAL-mode SQLite file), used
  when no database URL is configured.
* :class:`PostgresStore` — **Neon PostgreSQL** (or any Postgres), used when the
  ``DB_URL`` environment variable is set. All caches (search results, media
  metadata, Telegram ``file_id``\\ s, settings) are written to Neon through a
  ``psycopg`` **connection pool**.

Both backends create their schema automatically on first use
(:func:`SQLiteStore` runs ``SCHEMA``; :class:`PostgresStore` runs
``PG_SCHEMA_STATEMENTS``), so no manual migration step is needed.

Postgres schema (``PG_SCHEMA_STATEMENTS``)
-----------------------------------------
.. code-block:: sql

    kv             — generic cache (language, track registry, markers)
    search_cache   — search results: query_key PK, indexed by search keyword
    media_cache    — per-URL media metadata: url_hash PK, indexed by url
    file_cache     — Telegram file_ids: file_key PK, indexed by file_id
    meta           — schema_version etc.

Every table carries ``created_at`` and ``updated_at`` (unix seconds) and has
indexes on those timestamps plus on its lookup column, so TTL reads, prefix
scans (``LIKE 'search7:%'``) and purge jobs stay fast as the cache grows.

TTL semantics match the old cache exactly: a read with ``ttl=None`` never
expires; otherwise the entry is valid while ``0 <= now - created_at < ttl``.
A background thread purges entries older than ``max_age`` (default 30 days) so
the database cannot grow without bound.
"""

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from urllib.parse import urlsplit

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

# ---------------------------------------------------------------------------
# Cache-key routing — which dedicated table a key belongs to.
# The same routing is used by SQLiteStore (documented, keys unchanged) and by
# PostgresStore (which physically stores the family in its own table).
# ---------------------------------------------------------------------------

# Search-result keys: <prefix>:<scope>:<limit-or-id>:<query>
SEARCH_KEY_PREFIXES = ("search7:", "ytsearch6:", "related2:", "searchm:")
# Per-URL media metadata / sent-post file_ids: media:<hash>, tgmedia:<url>
MEDIA_KEY_PREFIXES = ("media:", "tgmedia:")
# Telegram file_id lookups: tgfile2:<track url>, tgpostaudio:<post key>
FILE_KEY_PREFIXES = ("tgfile2:", "tgpostaudio:")


def route_key(key):
    """Map a cache key to its table: "search" | "media" | "file" | "kv"."""
    key = str(key)
    if key.startswith(SEARCH_KEY_PREFIXES):
        return "search"
    if key.startswith(MEDIA_KEY_PREFIXES):
        return "media"
    if key.startswith(FILE_KEY_PREFIXES):
        return "file"
    return "kv"


def _search_keyword(key):
    """Best-effort search keyword column for a search cache key."""
    parts = str(key).split(":", 3)
    return parts[3] if len(parts) == 4 else str(key)


def _url_column(key):
    """URL-ish suffix of a media/file key (e.g. tgmedia:<url> -> <url>)."""
    key = str(key)
    for prefix in MEDIA_KEY_PREFIXES + FILE_KEY_PREFIXES:
        if key.startswith(prefix):
            return key[len(prefix):]
    return key


# ---------------------------------------------------------------------------
# PostgreSQL (Neon) schema — created automatically by PostgresStore.__init__.
# ---------------------------------------------------------------------------

PG_SCHEMA_STATEMENTS = [
    # Generic cache
    """
    CREATE TABLE IF NOT EXISTS kv (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_kv_created ON kv(created_at)",
    # Fast prefix scans used by the admin "clear search cache" action
    "CREATE INDEX IF NOT EXISTS idx_kv_key_pattern ON kv(key text_pattern_ops)",
    # Search results, keyed by the full cache key, indexed by keyword + times
    """
    CREATE TABLE IF NOT EXISTS search_cache (
        query_key  TEXT PRIMARY KEY,
        query      TEXT NOT NULL,
        value      TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_search_query ON search_cache(query)",
    "CREATE INDEX IF NOT EXISTS idx_search_created ON search_cache(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_search_updated ON search_cache(updated_at)",
    # Media metadata (downloaded posts) keyed by URL hash, indexed by URL
    """
    CREATE TABLE IF NOT EXISTS media_cache (
        url_hash   TEXT PRIMARY KEY,
        cache_key  TEXT NOT NULL,
        url        TEXT NOT NULL,
        title      TEXT,
        value      TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_media_url ON media_cache(url)",
    "CREATE INDEX IF NOT EXISTS idx_media_cache_key ON media_cache(cache_key text_pattern_ops)",
    "CREATE INDEX IF NOT EXISTS idx_media_created ON media_cache(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_media_updated ON media_cache(updated_at)",
    # Telegram file_ids, indexed by file_id for expiry checks / dedupe
    """
    CREATE TABLE IF NOT EXISTS file_cache (
        file_key   TEXT PRIMARY KEY,
        file_id    TEXT,
        source_url TEXT,
        value      TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_file_id ON file_cache(file_id)",
    "CREATE INDEX IF NOT EXISTS idx_file_created ON file_cache(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_file_updated ON file_cache(updated_at)",
    # Bookkeeping (schema_version, …)
    """
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
]


def db_url_from_env():
    """The Neon/Postgres connection URL — env var name is exactly ``DB_URL``."""
    return (os.getenv("DB_URL") or "").strip()


def safe_dsn(dsn):
    """DSN with credentials removed — safe to write to logs."""
    try:
        parts = urlsplit(dsn)
        host = parts.hostname or "?"
        if parts.port:
            host += f":{parts.port}"
        return f"{parts.scheme}://{host}{parts.path}"
    except Exception:
        return "<DB_URL>"


def normalize_dsn(dsn):
    dsn = (dsn or "").strip()
    if dsn.startswith("postgres://"):  # Neon exports both spellings
        dsn = "postgresql://" + dsn[len("postgres://"):]
    return dsn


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

    Also ``backend = "sqlite"``; the dedicated search/media/file key families
    documented in :func:`route_key` live in the single ``kv`` table here.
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
        self._conn.execute("PRAGMA journal_mode=WAL")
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


class PostgresStore:
    """Neon PostgreSQL cache with a psycopg connection pool.

    Same API and TTL semantics as :class:`SQLiteStore`, but the three hottest
    cache families are stored in dedicated, indexed tables (see
    :data:`PG_SCHEMA_STATEMENTS`):

    ==============  =====================================================
    key family      table
    ==============  =====================================================
    ``search*``     ``search_cache`` (keyword, created/updated indexes)
    ``media*``      ``media_cache`` (URL hash / URL indexes)
    ``tgfile*``     ``file_cache`` (file_id / source URL indexes)
    everything else ``kv``
    ==============  =====================================================

    Every read/write goes through the pool (no per-call connect cost), the
    schema is created automatically on first use, and a background thread
    applies the same 30-day retention cap as SQLite. Database errors are
    logged and treated as a cache miss — a Neon outage must never crash a
    bot worker thread.
    """

    backend = "postgres"

    def __init__(self, dsn, max_age=DEFAULT_MAX_AGE, purge_interval=3600,
                 min_pool=1, max_pool=10):
        try:
            import psycopg
            from psycopg_pool import ConnectionPool
        except ImportError as e:  # pragma: no cover - env without the driver
            raise RuntimeError(
                "DB_URL is set but psycopg is not installed "
                "(pip install 'psycopg[binary,pool]')") from e
        self._psycopg = psycopg
        self.max_age = max_age
        self.dsn = normalize_dsn(dsn)
        # Fail fast (5 s) on an unreachable/invalid URL so open_store can fall
        # back to SQLite instead of waiting for the pool's 30 s checkout timeout.
        with psycopg.connect(self.dsn, connect_timeout=5, application_name="musics-bot") as probe:
            probe.execute("SELECT 1")
        self._pool = ConnectionPool(
            self.dsn, min_size=min_pool, max_size=max_pool, open=True, timeout=10,
            # prepare_threshold=None disables prepared statements: Neon's pooled
            # endpoint (pgbouncer) is happier without them for a cache workload.
            kwargs={"connect_timeout": 10, "application_name": "musics-bot",
                    "prepare_threshold": None})
        with self._pool.connection() as conn:
            for statement in PG_SCHEMA_STATEMENTS:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (str(SCHEMA_VERSION),))
        self._stop = threading.Event()
        self._purge_interval = purge_interval
        self._purge_thread = threading.Thread(target=self._purge_loop, daemon=True,
                                              name="db-purge-pg")
        self._purge_thread.start()

    # ---------- internals ----------

    def _row(self, key):
        """(created_at, value_text) for `key` routed to its table, or None."""
        table = route_key(key)
        if table == "search":
            sql, arg = "SELECT created_at, value FROM search_cache WHERE query_key = %s", key
        elif table == "media":
            sql = "SELECT created_at, value FROM media_cache WHERE url_hash = %s"
            arg = hashlib.sha256(str(key).encode()).hexdigest()
        elif table == "file":
            sql, arg = "SELECT created_at, value FROM file_cache WHERE file_key = %s", key
        else:
            sql, arg = "SELECT created_at, value FROM kv WHERE key = %s", key
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (arg,))
                return cur.fetchone()

    def _execute(self, sql, params=None, commit=True):
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                if commit:
                    conn.commit()
                return cur

    # ---------- reads ----------

    def get(self, key, ttl=None):
        """Return the value for `key`, or None if missing / expired / DB error."""
        try:
            row = self._row(key)
        except Exception as e:
            log.warning("PostgreSQL cache read failed (%s)", type(e).__name__)
            return None
        if row is None:
            return None
        created_at, value_text = row
        if ttl is not None and not 0 <= time.time() - created_at < ttl:
            return None
        try:
            return json.loads(value_text)
        except ValueError:
            return None

    def count(self):
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT (SELECT COUNT(*) FROM kv) "
                        "+ (SELECT COUNT(*) FROM search_cache) "
                        "+ (SELECT COUNT(*) FROM media_cache) "
                        "+ (SELECT COUNT(*) FROM file_cache)")
                    return cur.fetchone()[0]
        except Exception as e:
            log.warning("PostgreSQL cache count failed (%s)", type(e).__name__)
            return 0

    # ---------- writes ----------

    def set(self, key, value):
        self.set_many({key: value})

    def set_many(self, values):
        """Persist a batch in one transaction, routed per key family."""
        if not values:
            return
        now = time.time()
        rows = {"kv": [], "search": [], "media": [], "file": []}
        for key, value in values.items():
            try:
                text = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError) as e:
                log.warning("Failed to serialize cache entry %r: %s", key, e)
                continue
            table = route_key(key)
            if table == "search":
                rows["search"].append((_search_keyword(key), text, now, now, key))
            elif table == "media":
                title = value.get("title") if isinstance(value, dict) else None
                rows["media"].append((
                    hashlib.sha256(str(key).encode()).hexdigest(),
                    str(key), _url_column(key), title, text, now, now))
            elif table == "file":
                file_id = value if isinstance(value, str) else None
                rows["file"].append((str(key), file_id, _url_column(key), text, now, now))
            else:
                rows["kv"].append((str(key), text, now, now))
        statements = {
            "kv": "INSERT INTO kv(key, value, created_at, updated_at) "
                  "VALUES (%s, %s, %s, %s) ON CONFLICT (key) DO UPDATE SET "
                  "value = EXCLUDED.value, created_at = EXCLUDED.created_at, "
                  "updated_at = EXCLUDED.updated_at",
            "search": "INSERT INTO search_cache(query, value, created_at, updated_at, query_key) "
                      "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (query_key) DO UPDATE SET "
                      "query = EXCLUDED.query, value = EXCLUDED.value, "
                      "created_at = EXCLUDED.created_at, updated_at = EXCLUDED.updated_at",
            "media": "INSERT INTO media_cache(url_hash, cache_key, url, title, value, "
                     "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (url_hash) DO UPDATE SET cache_key = EXCLUDED.cache_key, "
                     "url = EXCLUDED.url, title = EXCLUDED.title, value = EXCLUDED.value, "
                     "created_at = EXCLUDED.created_at, updated_at = EXCLUDED.updated_at",
            "file": "INSERT INTO file_cache(file_key, file_id, source_url, value, "
                    "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (file_key) DO UPDATE SET file_id = EXCLUDED.file_id, "
                    "source_url = EXCLUDED.source_url, value = EXCLUDED.value, "
                    "created_at = EXCLUDED.created_at, updated_at = EXCLUDED.updated_at",
        }
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    for table, table_rows in rows.items():
                        if table_rows:
                            cur.executemany(statements[table], table_rows)
                    conn.commit()
        except Exception as e:
            log.warning("PostgreSQL cache write failed (%s)", type(e).__name__)

    def import_rows(self, rows):
        """Insert raw (key, json_text, created_at) rows — used by the legacy migration.

        Rows are routed to the same dedicated tables a live write would use,
        so a migrated ``tgfile2:`` key is readable through the normal path.
        """
        if not rows:
            return 0
        grouped = {"kv": [], "search": [], "media": [], "file": []}
        for key, text, created in rows:
            table = route_key(key)
            if table == "search":
                grouped["search"].append((_search_keyword(key), text, created, created, key))
            elif table == "media":
                grouped["media"].append((
                    hashlib.sha256(str(key).encode()).hexdigest(), str(key),
                    _url_column(key), None, text, created, created))
            elif table == "file":
                try:
                    value = json.loads(text)
                except ValueError:
                    value = None
                grouped["file"].append((str(key), value if isinstance(value, str) else None,
                                        _url_column(key), text, created, created))
            else:
                grouped["kv"].append((str(key), text, created, created))
        statements = {
            "kv": "INSERT INTO kv(key, value, created_at, updated_at) "
                  "VALUES (%s, %s, %s, %s) ON CONFLICT (key) DO NOTHING",
            "search": "INSERT INTO search_cache(query, value, created_at, updated_at, query_key) "
                      "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (query_key) DO NOTHING",
            "media": "INSERT INTO media_cache(url_hash, cache_key, url, title, value, "
                     "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (url_hash) DO NOTHING",
            "file": "INSERT INTO file_cache(file_key, file_id, source_url, value, "
                    "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (file_key) DO NOTHING",
        }
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    for table, table_rows in grouped.items():
                        if table_rows:
                            cur.executemany(statements[table], table_rows)
                    conn.commit()
            return len(rows)
        except Exception as e:
            log.warning("PostgreSQL legacy import failed (%s)", type(e).__name__)
            return 0

    # ---------- deletes ----------

    def delete(self, key):
        table = route_key(key)
        try:
            if table == "search":
                self._execute("DELETE FROM search_cache WHERE query_key = %s", (key,))
            elif table == "media":
                self._execute("DELETE FROM media_cache WHERE url_hash = %s",
                              (hashlib.sha256(str(key).encode()).hexdigest(),))
            elif table == "file":
                self._execute("DELETE FROM file_cache WHERE file_key = %s", (key,))
            else:
                self._execute("DELETE FROM kv WHERE key = %s", (key,))
        except Exception as e:
            log.warning("PostgreSQL cache delete failed (%s)", type(e).__name__)

    def keys_with_prefix(self, prefix):
        like = prefix + "%"
        found = []
        queries = (
            ("SELECT key FROM kv WHERE key LIKE %s",),
            ("SELECT query_key FROM search_cache WHERE query_key LIKE %s",),
            ("SELECT cache_key FROM media_cache WHERE cache_key LIKE %s",),
            ("SELECT file_key FROM file_cache WHERE file_key LIKE %s",),
        )
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    for (sql,) in queries:
                        cur.execute(sql, (like,))
                        found.extend(row[0] for row in cur.fetchall())
        except Exception as e:
            log.warning("PostgreSQL prefix scan failed (%s)", type(e).__name__)
        return found

    def delete_prefixes(self, prefixes):
        """Delete every entry whose key starts with one of `prefixes`. Returns the count."""
        keys = []
        for p in prefixes:
            keys.extend(self.keys_with_prefix(p))
        if not keys:
            return 0
        deleted = 0
        for key in keys:
            table = route_key(key)
            try:
                if table == "search":
                    sql, arg = "DELETE FROM search_cache WHERE query_key = %s", key
                elif table == "media":
                    sql = "DELETE FROM media_cache WHERE url_hash = %s"
                    arg = hashlib.sha256(str(key).encode()).hexdigest()
                elif table == "file":
                    sql, arg = "DELETE FROM file_cache WHERE file_key = %s", key
                else:
                    sql, arg = "DELETE FROM kv WHERE key = %s", key
                with self._pool.connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(sql, (arg,))
                        deleted += cur.rowcount or 0
                    conn.commit()
            except Exception as e:
                log.warning("PostgreSQL prefix delete failed (%s)", type(e).__name__)
        return deleted

    def delete_all(self):
        """Delete every cache entry (not meta). Returns the count."""
        total = 0
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    for table in ("kv", "search_cache", "media_cache", "file_cache"):
                        cur.execute(f"DELETE FROM {table}")
                        total += cur.rowcount or 0
                    conn.commit()
        except Exception as e:
            log.warning("PostgreSQL cache clear failed (%s)", type(e).__name__)
        return total

    # ---------- maintenance ----------

    def purge_expired(self, max_age=None):
        """Delete entries older than `max_age` seconds; returns the number removed."""
        cutoff = time.time() - (max_age if max_age is not None else self.max_age)
        removed = 0
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    for table in ("kv", "search_cache", "media_cache", "file_cache"):
                        cur.execute(f"DELETE FROM {table} WHERE created_at < %s", (cutoff,))
                        removed += cur.rowcount or 0
                    conn.commit()
        except Exception as e:
            log.warning("PostgreSQL cache purge failed (%s)", type(e).__name__)
        return removed

    def _purge_loop(self):
        while not self._stop.wait(self._purge_interval):
            removed = self.purge_expired()
            if removed:
                log.info("Purged %d cache entries older than the retention cap", removed)

    def close(self):
        self._stop.set()
        try:
            self._pool.close()
        except Exception:
            pass


def open_store(sqlite_path, db_url=None, max_age=DEFAULT_MAX_AGE, purge_interval=3600):
    """Open the configured cache backend.

    ``DB_URL`` (Neon PostgreSQL) wins when set; the database schema is created
    automatically. If the URL is unusable the bot falls back to the local
    SQLite file instead of going down.
    """
    if db_url is None:
        db_url = db_url_from_env()
    db_url = (db_url or "").strip()
    if db_url:
        try:
            store = PostgresStore(db_url, max_age=max_age, purge_interval=purge_interval)
            log.info("📦 PostgreSQL cache at %s (pool ready)", safe_dsn(db_url))
            return store
        except Exception as e:
            log.error("DB_URL store unavailable (%s: %s); falling back to SQLite at %s",
                      type(e).__name__, e, sqlite_path)
    return SQLiteStore(sqlite_path, max_age=max_age, purge_interval=purge_interval)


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
