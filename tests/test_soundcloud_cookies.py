import ast
import os
import tempfile
import unittest
from contextlib import contextmanager
from http.cookiejar import MozillaCookieJar
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlparse

import requests

source = ast.parse(Path('app.py').read_text())
names = {'soundcloud_cookies', 'soundcloud_ytdlp_options', 'sc_get'}
module = ast.Module(body=[n for n in source.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[])
env = {'SimpleCookie': SimpleCookie, 'CookieError': CookieError, 'contextmanager': contextmanager,
       'MozillaCookieJar': MozillaCookieJar, 'tempfile': tempfile, 'os': os, 'urlparse': urlparse,
       'log': Mock()}
exec(compile(module, 'app.py', 'exec'), env)

class SoundCloudCookieTests(unittest.TestCase):
    def setUp(self):
        env['SC_COOKIES'] = {}
        env['http'] = requests.Session()
        env['sc_guest_http'] = requests.Session()
        env['sc_client_id'] = lambda refresh=False: 'client'

    def test_parse_and_guest(self):
        self.assertEqual(env['soundcloud_cookies'](''), {})
        self.assertEqual(env['soundcloud_cookies']('Cookie: oauth_token=secret; session=abc'),
                         {'oauth_token': 'secret', 'session': 'abc'})
        self.assertEqual(env['soundcloud_cookies']('oauth_token=secret\nInjected: bad'), {})
        with env['soundcloud_ytdlp_options']({'quiet': True}) as opts:
            self.assertEqual(opts, {'quiet': True})

    def test_temp_jar_removed_and_domain_scoped(self):
        env['SC_COOKIES'] = {'oauth_token': 'secret'}
        env['http'].cookies.set('oauth_token', 'secret', domain='.soundcloud.com', path='/', secure=True)
        with env['soundcloud_ytdlp_options']({}) as opts:
            path = opts['cookiefile']
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            jar = MozillaCookieJar(path); jar.load(ignore_discard=True, ignore_expires=True)
            self.assertEqual([(c.name, c.value, c.domain) for c in jar], [('oauth_token', 'secret', '.soundcloud.com')])
        self.assertFalse(os.path.exists(path))

    def test_auth_retry_guest_and_no_token_to_other_host(self):
        env['SC_COOKIES'] = {'oauth_token': 'secret'}
        unauthorized = Mock(status_code=401)
        ok = Mock(status_code=200); ok.json.return_value = {'ok': True}
        env['http'].get = Mock(side_effect=[unauthorized, ok])
        env['sc_guest_http'].get = Mock(return_value=ok)
        self.assertEqual(env['sc_get']('https://api-v2.soundcloud.com/search'), {'ok': True})
        self.assertEqual(env['http'].get.call_args_list[0].kwargs['headers'], {'Authorization': 'OAuth secret'})
        self.assertEqual(env['sc_guest_http'].get.call_args.kwargs['headers'], {})
        env['sc_get']('https://example.com/stream')
        self.assertEqual(env['http'].get.call_args_list[1].kwargs['headers'], {})

if __name__ == '__main__': unittest.main()
