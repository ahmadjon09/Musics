"""Tests for the persistent SQLite cache (db.py) and the app.py cache wrappers.

The old JSON-file cache is gone: all values live in one WAL-mode SQLite
database, so a restart/rebuild keeps search results, Telegram file_ids,
Shazam results and settings. These tests need only the standard library.
"""
import ast
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from db import SQLiteStore, migrate_legacy_json, read_legacy_json

TREE = ast.parse(Path('app.py').read_text())
WRAPPERS = ast.Module(
    body=[n for n in TREE.body if isinstance(n, ast.FunctionDef)
          and n.name in {'_read_cache', 'cache_get', 'cache_set_many', 'cache_set', 'cache_size'}],
    type_ignores=[])


def make_wrappers(store):
    """Execute the app.py cache wrapper functions against a real SQLiteStore."""
    env = {'store': store, 'CACHE_TTL': 86400, 'log': Mock(),
           'read_legacy_json': read_legacy_json}
    exec(compile(WRAPPERS, 'app.py', 'exec'), env)
    return env


class SQLiteStoreTests(unittest.TestCase):
    def test_meta_survives_reopen_and_purge(self):
        # The extra-bots registry lives in meta: the 30-day kv purge must
        # never delete bot tokens (a purged registry would orphan webhooks).
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / 'cache.db')
            store = SQLiteStore(path)
            store.set_meta("multibots", {"777": {"token": "t", "username": "b"}})
            self.assertEqual(store.get_meta("multibots"),
                             {"777": {"token": "t", "username": "b"}})
            store.set("old-entry", "x")
            removed = store.purge_expired(max_age=-1)  # purge everything purgeable
            self.assertGreaterEqual(removed, 1)
            self.assertEqual(store.get_meta("multibots"),
                             {"777": {"token": "t", "username": "b"}})
            store.delete_meta("multibots")
            self.assertIsNone(store.get_meta("multibots"))
            store.close()
            reopened = SQLiteStore(path)
            self.assertIsNone(reopened.get_meta("multibots"))

    def test_entries_survive_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / 'cache.db')
            store = SQLiteStore(path)
            store.set('tgfile2:song', 'telegram-file-id')
            store.set_many({f'yttrack:{n}': {'id': n} for n in range(20)})
            store.close()
            # Simulate a restart: a brand-new connection to the same file.
            reopened = SQLiteStore(path)
            self.assertEqual(reopened.get('tgfile2:song', ttl=None), 'telegram-file-id')
            self.assertEqual(reopened.get('yttrack:7', ttl=None), {'id': 7})
            self.assertEqual(reopened.count(), 21)
            reopened.close()

    def test_ttl_semantics_match_the_old_cache(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            store.set('short', 'v')
            store.set('forever', 'v')
            self.assertEqual(store.get('short', ttl=10), 'v')
            self.assertEqual(store.get('forever', ttl=None), 'v')
            # Age the entry beyond the ttl by rewriting created_at.
            with store._lock, store._conn:
                store._conn.execute("UPDATE kv SET created_at = ? WHERE key = 'short'",
                                    (time.time() - 100,))
            self.assertIsNone(store.get('short', ttl=10))
            self.assertEqual(store.get('short', ttl=None), 'v')  # ttl=None never expires
            self.assertEqual(store.get('forever', ttl=10), 'v')
            self.assertIsNone(store.get('missing'))
            store.close()

    def test_unserializable_value_is_skipped_not_poisoning(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            store.set('good', 'before')
            store.set('bad', object())
            store.set('good-2', 'after')
            self.assertEqual(store.get('good', ttl=None), 'before')
            self.assertIsNone(store.get('bad', ttl=None))
            self.assertEqual(store.get('good-2', ttl=None), 'after')
            store.close()

    def test_batch_write_is_one_transaction_and_visible_to_readers(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            store.set_many({f'k{n}': n for n in range(50)})
            self.assertEqual(store.count(), 50)
            for n in range(50):
                self.assertEqual(store.get(f'k{n}', ttl=None), n)
            store.close()

    def test_concurrent_readers_during_writes(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            errors = []

            def writer():
                for n in range(200):
                    store.set(f'w{n}', n)

            def reader():
                try:
                    for _ in range(200):
                        store.get('w0', ttl=None)
                        store.count()
                except Exception as e:  # pragma: no cover
                    errors.append(e)

            threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(errors, [])
            self.assertEqual(store.count(), 200)
            store.close()

    def test_purge_expired_removes_only_old_entries(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'), max_age=100, purge_interval=3600)
            store.set('new', 1)
            with store._lock, store._conn:
                store._conn.execute("UPDATE kv SET created_at = ? WHERE key = 'new'",
                                    (time.time() - 500,))
                store._conn.execute("INSERT OR REPLACE INTO kv VALUES ('old', '1', ?)",
                                    (time.time() - 500,))
            self.assertEqual(store.purge_expired(), 2)
            self.assertEqual(store.count(), 0)
            store.set('fresh', 1)
            self.assertEqual(store.purge_expired(), 0)
            self.assertEqual(store.count(), 1)
            store.close()

    def test_legacy_json_migration(self):
        with tempfile.TemporaryDirectory() as d:
            legacy = Path(d) / 'cache.json'
            legacy.write_text(json.dumps({
                'tgfile2:song': {'v': 'file-id', 't': time.time()},
                'lang:42': {'v': 'uz', 't': time.time() - 10},
                'broken': {'t': time.time()},               # missing value -> skipped
                'bad-time': {'v': 1, 't': 'yesterday'},     # bad timestamp -> skipped
                'not-an-object': ['x'],
            }))
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            migrated = migrate_legacy_json(str(legacy), store)
            self.assertEqual(migrated, 2)
            self.assertEqual(store.get('tgfile2:song', ttl=None), 'file-id')
            self.assertEqual(store.get('lang:42', ttl=None), 'uz')
            # TTL is evaluated against the original legacy timestamp.
            self.assertIsNone(store.get('lang:42', ttl=5))
            self.assertEqual(store.get('lang:42', ttl=60), 'uz')
            self.assertIsNone(store.get('broken', ttl=None))
            store.close()

    def test_read_legacy_json_rejects_non_object(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'cache.json'
            bad.write_text(json.dumps(['not', 'an', 'object']))
            with self.assertRaises(ValueError):
                read_legacy_json(str(bad))


class AppWrapperTests(unittest.TestCase):
    """The app.py wrappers (cache_get/cache_set/...) delegate to the SQLite store."""

    def test_wrappers_roundtrip_and_migration_reader(self):
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(str(Path(d) / 'cache.db'))
            env = make_wrappers(store)
            env['cache_set']('tgfile2:song', 'telegram-file-id')
            self.assertEqual(env['cache_get']('tgfile2:song', ttl=None), 'telegram-file-id')
            self.assertEqual(env['cache_size'](), 1)
            env['cache_set_many']({'a': 1, 'b': 2})
            self.assertEqual(env['cache_size'](), 3)
            self.assertEqual(env['cache_get']('a'), 1)  # default CACHE_TTL
            # _read_cache still understands the legacy JSON format (migration path)
            legacy = Path(d) / 'cache.json'
            legacy.write_text(json.dumps({'k': {'v': 'x', 't': time.time()}, 'bad': ['y']}))
            read = env['_read_cache'](str(legacy))
            self.assertEqual(set(read), {'k'})
            self.assertEqual(read['k']['v'], 'x')
            store.close()


if __name__ == '__main__':
    unittest.main()
