"""Cache backend tests: key routing, the Neon PostgreSQL store, open_store.

The Postgres integration part runs against a real PostgreSQL server when the
optional ``pgserver`` package is installed (``pip install pgserver``) and is
skipped otherwise — no external database is required.
"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from db import (DEFAULT_MAX_AGE, PG_SCHEMA_STATEMENTS, SQLiteStore, db_url_from_env,
                migrate_legacy_json, normalize_dsn, open_store, route_key, safe_dsn)

try:
    import pgserver
except ImportError:  # pragma: no cover - optional test dependency
    pgserver = None


class RouteKeyTests(unittest.TestCase):
    def test_search_keys_route_to_search_cache(self):
        for key in ("search7:scope:30:query", "ytsearch6:direct:30:query",
                    "related2:scope:yt_abcdefghijk", "searchm:s:d:30:query"):
            self.assertEqual(route_key(key), "search", key)

    def test_media_keys_route_to_media_cache(self):
        self.assertEqual(route_key("media:abc123"), "media")
        self.assertEqual(route_key("tgmedia:https://tiktok.com/x"), "media")

    def test_file_keys_route_to_file_cache(self):
        self.assertEqual(route_key("tgfile2:https://youtube.com/watch?v=x"), "file")
        self.assertEqual(route_key("tgpostaudio:key123"), "file")

    def test_everything_else_stays_in_kv(self):
        for key in ("lang:42", "yttrack:yt_abcdefghijk", "shazam:abc",
                    "sc_client_id", "unavailable8:youtube:direct:hash"):
            self.assertEqual(route_key(key), "kv", key)


class DsnTests(unittest.TestCase):
    def test_db_url_env_var_name_is_exactly_db_url(self):
        with patch.dict(os.environ, {"DB_URL": "postgresql://x/y"}):
            self.assertEqual(db_url_from_env(), "postgresql://x/y")
        with patch.dict(os.environ, {"DB_URL": "  "}):
            self.assertEqual(db_url_from_env(), "")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(db_url_from_env(), "")

    def test_postgres_scheme_is_normalized(self):
        self.assertEqual(normalize_dsn("postgres://h/db"), "postgresql://h/db")
        self.assertEqual(normalize_dsn("postgresql://h/db"), "postgresql://h/db")

    def test_safe_dsn_strips_credentials(self):
        dsn = "postgresql://user:secret@ep-abc.neon.tech:5432/neondb?sslmode=require"
        safe = safe_dsn(dsn)
        self.assertNotIn("secret", safe)
        self.assertNotIn("user", safe)
        self.assertIn("ep-abc.neon.tech", safe)


class SchemaTests(unittest.TestCase):
    def test_pg_schema_creates_required_tables_and_indexes(self):
        sql = "\n".join(PG_SCHEMA_STATEMENTS)
        # tables
        for table in ("kv", "search_cache", "media_cache", "file_cache", "meta"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", sql)
        # required indexes: search keyword, media url/hash, file_id, timestamps
        for index in ("idx_search_query", "idx_search_created", "idx_search_updated",
                      "idx_media_url", "idx_media_created", "idx_media_updated",
                      "idx_file_id", "idx_file_created", "idx_file_updated",
                      "idx_kv_created"):
            self.assertIn(index, sql)
        # timestamps on every cache table
        for table_block in ("search_cache", "media_cache", "file_cache"):
            start = sql.index(f"CREATE TABLE IF NOT EXISTS {table_block}")
            block = sql[start:sql.index(")", start)]
            self.assertIn("created_at", block)
            self.assertIn("updated_at", block)

    def test_open_store_without_db_url_uses_sqlite(self):
        with tempfile.TemporaryDirectory() as d:
            store = open_store(str(Path(d) / "cache.db"), db_url="")
            try:
                self.assertIsInstance(store, SQLiteStore)
                self.assertEqual(store.backend, "sqlite")
            finally:
                store.close()


class SqliteRoutingTests(unittest.TestCase):
    """The SQLite backend accepts the same key families (single kv table)."""

    def test_roundtrip_and_prefix_ops_for_every_family(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / "cache.db"))
            store.set_many({
                "search7:s:30:hello": [{"id": 1}],
                "media:hash1": {"url": "https://x", "title": "T"},
                "tgfile2:https://y": "FILE_ID",
                "lang:1": "uz",
            })
            self.assertEqual(store.get("search7:s:30:hello", ttl=60), [{"id": 1}])
            self.assertEqual(store.get("media:hash1", ttl=None)["title"], "T")
            self.assertEqual(store.get("tgfile2:https://y", ttl=None), "FILE_ID")
            self.assertEqual(sorted(store.keys_with_prefix("search") + store.keys_with_prefix("media")
                                    + store.keys_with_prefix("tgfile")),
                             ["media:hash1", "search7:s:30:hello", "tgfile2:https://y"])
            self.assertEqual(store.delete_prefixes(["search7:"]), 1)
            self.assertEqual(store.count(), 3)
            store.close()


@unittest.skipIf(pgserver is None, "pgserver not installed (pip install pgserver)")
class PostgresStoreTests(unittest.TestCase):
    """Integration tests against a real PostgreSQL server."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="musics-pgtest-")
        cls.server = pgserver.get_server(cls.tmpdir)
        cls.dsn = cls.server.get_uri()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.server.cleanup()
        except Exception:
            pass

    def _store(self, **kwargs):
        from db import PostgresStore
        store = PostgresStore(self.dsn, purge_interval=3600, **kwargs)
        store.delete_all()  # tests share one server — start from a clean slate
        self.addCleanup(store.close)
        return store

    def test_schema_is_created_automatically(self):
        store = self._store()
        with store._pool.connection() as conn:
            rows = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'").fetchall()
        names = {row[0] for row in rows}
        self.assertTrue({"kv", "search_cache", "media_cache", "file_cache", "meta"} <= names)
        with store._pool.connection() as conn:
            indexes = {row[0] for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()}
        self.assertIn("idx_search_query", indexes)
        self.assertIn("idx_media_url", indexes)
        self.assertIn("idx_file_id", indexes)

    def test_key_families_land_in_their_dedicated_tables(self):
        store = self._store()
        store.set_many({
            "search7:s:30:hello": [{"id": 1}],
            "ytsearch6:direct:30:hello": [{"id": 2}],
            "media:abc": {"url": "https://tiktok.com/x", "title": "Clip"},
            "tgmedia:https://tiktok.com/x": [["video", "FILE-1"]],
            "tgfile2:https://youtube.com/watch?v=x": "TG-FILE-ID",
            "lang:7": "uz",
        })
        with store._pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM media_cache").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM file_cache").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0], 1)
            # indexed lookup columns hold the expected values
            row = conn.execute("SELECT file_id FROM file_cache").fetchone()
            self.assertEqual(row[0], "TG-FILE-ID")
        # public API still reads everything back
        self.assertEqual(store.get("search7:s:30:hello", ttl=30), [{"id": 1}])
        self.assertEqual(store.get("media:abc", ttl=None)["title"], "Clip")
        self.assertEqual(store.get("tgfile2:https://youtube.com/watch?v=x", ttl=None), "TG-FILE-ID")
        self.assertEqual(store.get("lang:7", ttl=None), "uz")

    def test_ttl_semantics_match_sqlite(self):
        store = self._store()
        store.set("short", "v")
        self.assertEqual(store.get("short", ttl=60), "v")
        with store._pool.connection() as conn:
            conn.execute("UPDATE kv SET created_at = %s WHERE key = 'short'",
                         (time.time() - 120,))
            conn.commit()
        self.assertIsNone(store.get("short", ttl=60))
        self.assertEqual(store.get("short", ttl=None), "v")  # ttl=None never expires

    def test_count_delete_prefixes_and_purge(self):
        store = self._store()
        store.set_many({f"search7:s:30:q{n}": [n] for n in range(5)})
        store.set_many({f"lang:{n}": n for n in range(3)})
        self.assertEqual(store.count(), 8)
        self.assertEqual(len(store.keys_with_prefix("search7:")), 5)
        self.assertEqual(store.delete_prefixes(["search7:"]), 5)
        self.assertEqual(store.count(), 3)
        with store._pool.connection() as conn:
            conn.execute("UPDATE kv SET created_at = %s", (time.time() - 90 * 24 * 3600,))
            conn.commit()
        removed = store.purge_expired(DEFAULT_MAX_AGE)
        self.assertEqual(removed, 3)
        self.assertEqual(store.count(), 0)

    def test_delete_all_keeps_meta(self):
        store = self._store()
        store.set_many({"a": 1, "search7:s:1:x": [1], "tgfile2:u": "f"})
        self.assertGreaterEqual(store.delete_all(), 3)
        self.assertEqual(store.count(), 0)
        with store._pool.connection() as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM meta WHERE key = 'schema_version'").fetchone())

    def test_concurrent_reads_and_writes(self):
        store = self._store()
        errors = []

        def writer():
            try:
                store.set_many({f"kv{i}": i for i in range(50)})
            except Exception as e:  # pragma: no cover
                errors.append(e)

        def reader():
            try:
                for _ in range(50):
                    store.get("kv1", ttl=None)
                    store.count()
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader)
                                                       for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(errors, [])
        self.assertEqual(store.count(), 50)

    def test_open_store_prefers_db_url_and_falls_back_on_bad_url(self):
        with tempfile.TemporaryDirectory() as d:
            store = open_store(str(Path(d) / "cache.db"), db_url=self.dsn)
            try:
                self.assertEqual(store.backend, "postgres")
                store.set("hello", {"ok": True})
                self.assertEqual(store.get("hello", ttl=None), {"ok": True})
            finally:
                store.close()
            # an unreachable URL must not crash the bot — SQLite fallback
            bad = open_store(str(Path(d) / "fallback.db"),
                             db_url="postgresql://user:pass@127.0.0.1:1/none?connect_timeout=1")
            try:
                self.assertEqual(bad.backend, "sqlite")
                bad.set("k", "v")
                self.assertEqual(bad.get("k", ttl=None), "v")
            finally:
                bad.close()

    def test_legacy_json_migration_imports_into_postgres(self):
        store = self._store()
        with tempfile.TemporaryDirectory() as d:
            legacy = Path(d) / "cache.json"
            legacy.write_text(json.dumps({
                "tgfile2:song": {"v": "file-id", "t": time.time()},
                "lang:42": {"v": "uz", "t": time.time()},
            }))
            self.assertEqual(migrate_legacy_json(str(legacy), store), 2)
        self.assertEqual(store.get("tgfile2:song", ttl=None), "file-id")
        self.assertEqual(store.get("lang:42", ttl=60), "uz")


if __name__ == "__main__":
    unittest.main()
