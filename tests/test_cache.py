"""Test cache persistence without starting the Telegram/Gradio application."""
import ast
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock


class CacheTests(unittest.TestCase):
    def test_updates_are_durable_and_preserve_existing_keys(self):
        tree = ast.parse(Path('app.py').read_text())
        module = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name in {'_save_cache', 'cache_set', 'cache_get'}],
                            type_ignores=[])
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'persistent' / 'cache.json')
            env = dict(os=os, json=json, time=time, CACHE_FILE=path, CACHE_TTL=86400,
                       _cache_lock=threading.Lock(), _cache={}, log=Mock())
            exec(compile(module, 'app.py', 'exec'), env)
            env['cache_set']('tgfile2:song', 'telegram-file-id')
            env['cache_set']('search3:query', [])
            # Disk already contains the entry; no daemon or sleep is required.
            restored = json.loads(Path(path).read_text())
            self.assertEqual(restored['tgfile2:song']['v'], 'telegram-file-id')
            env['_cache'] = restored
            self.assertEqual(env['cache_get']('tgfile2:song', ttl=None), 'telegram-file-id')
            self.assertFalse(Path(path + '.tmp').exists())
