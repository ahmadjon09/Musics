"""Test cache persistence without starting the Telegram/Gradio application."""
import ast
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch


TREE = ast.parse(Path('app.py').read_text())
CACHE_MODULE = ast.Module(
    body=[n for n in TREE.body if isinstance(n, ast.FunctionDef)
          and n.name in {'_read_cache', '_save_cache', 'cache_set_many', 'cache_set', 'cache_get'}],
    type_ignores=[])


class CacheTests(unittest.TestCase):
    def make_cache(self, directory):
        path = str(Path(directory) / 'persistent' / 'cache.json')
        env = dict(os=os, json=json, tempfile=tempfile, time=time, CACHE_FILE=path, CACHE_TTL=86400,
                   _cache_lock=threading.Lock(), _cache_write_lock=threading.Lock(), _cache={}, log=Mock())
        exec(compile(CACHE_MODULE, 'app.py', 'exec'), env)
        return env, Path(path)

    def test_updates_are_durable_and_preserve_existing_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            env, path = self.make_cache(directory)
            env['cache_set']('tgfile2:song', 'telegram-file-id')
            env['cache_set']('search3:query', [])
            # Disk already contains the entry; no daemon or sleep is required.
            restored = json.loads(path.read_text())
            self.assertEqual(restored['tgfile2:song']['v'], 'telegram-file-id')
            env['_cache'] = restored
            self.assertEqual(env['cache_get']('tgfile2:song', ttl=None), 'telegram-file-id')
            self.assertEqual(list(path.parent.glob('*.tmp')), [])
            self.assertEqual(list(path.parent.glob('.cache-*.tmp')), [])

    def test_batch_update_writes_once(self):
        with tempfile.TemporaryDirectory() as directory:
            env, path = self.make_cache(directory)
            save = Mock(wraps=env['_save_cache'])
            env['_save_cache'] = save
            env['cache_set_many']({f'yttrack:{n}': {'id': n} for n in range(20)})
            self.assertEqual(save.call_count, 1)
            self.assertEqual(len(json.loads(path.read_text())), 20)

    def test_disk_fsync_does_not_block_cache_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            env, _ = self.make_cache(directory)
            entered_fsync, release_fsync = threading.Event(), threading.Event()

            def blocking_fsync(_):
                entered_fsync.set()
                release_fsync.wait(2)

            writer = threading.Thread(target=lambda: env['cache_set']('new', 'available in memory'))
            reader = threading.Thread(target=lambda: env['cache_get']('new'))
            with patch.object(os, 'fsync', side_effect=blocking_fsync):
                writer.start()
                try:
                    self.assertTrue(entered_fsync.wait(1))
                    reader.start()
                    reader.join(1)
                    # The read finishes even though the writer is still inside fsync.
                    self.assertFalse(reader.is_alive())
                finally:
                    release_fsync.set()
                    writer.join(2)
                    if reader.is_alive():
                        reader.join(2)
            self.assertFalse(writer.is_alive())
            self.assertEqual(env['cache_get']('new'), 'available in memory')

    def test_bad_entries_are_ignored_instead_of_breaking_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            env, path = self.make_cache(directory)
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({
                'good': {'v': False, 't': time.time()},
                'missing-value': {'t': time.time()},
                'missing-time': {'v': 'old'},
                'bad-time': {'v': 'old', 't': 'yesterday'},
                'not-an-object': ['broken'],
            }))
            env['_cache'] = env['_read_cache'](str(path))
            self.assertEqual(set(env['_cache']), {'good'})
            self.assertFalse(env['cache_get']('good'))
            env['_cache']['bad-time'] = {'v': 'bad', 't': 'yesterday'}
            self.assertIsNone(env['cache_get']('bad-time', ttl=None))
            self.assertIsNone(env['cache_get']('missing-value', ttl=None))

    def test_unserializable_update_does_not_poison_later_saves(self):
        with tempfile.TemporaryDirectory() as directory:
            env, path = self.make_cache(directory)
            env['cache_set']('good', 'before')
            env['cache_set']('bad', object())
            env['cache_set']('good-2', 'after')
            restored = json.loads(path.read_text())
            self.assertNotIn('bad', restored)
            self.assertEqual(restored['good-2']['v'], 'after')
            env['log'].warning.assert_called()


if __name__ == '__main__':
    unittest.main()
