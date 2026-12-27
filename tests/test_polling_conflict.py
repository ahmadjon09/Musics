"""Telegram 409 Conflict handling (run_bot + _close_all_connections).

The user-facing promise: before every polling attempt the bot closes ALL of
its connections (long-poll loop, webhook, shared HTTP session), and when
Telegram reports 409 ("another getUpdates instance is running") the poller
STOPS cleanly instead of hammering Telegram every 0.25 s — run_bot then backs
off for 60 s and restarts from a clean slate.
"""
import ast
import logging
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import requests
import telebot
from telebot import apihelper
from telebot.apihelper import ApiTelegramException

# Extract exactly the pieces under test — never import app.py (it would start
# side threads / bind ports).
source = ast.parse(Path('app.py').read_text())
FUNCTIONS = {'_close_all_connections', 'run_bot', '_LogExceptions'}
module = ast.Module(body=[node for node in source.body
                          if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in FUNCTIONS],
                    type_ignores=[])


class FakeBot:
    """Records every connection-related call; no network."""

    def __init__(self, on_polling=None):
        self.calls = []
        self.on_polling = on_polling
        # The private flag telebot latches on stop_polling() and checks when
        # infinity_polling() starts — model it as already latched.
        self._TeleBot__stop_polling = threading.Event()
        self._TeleBot__stop_polling.set()

    def stop_polling(self):
        self.calls.append('stop_polling')
        self._TeleBot__stop_polling.set()

    def delete_webhook(self, **kwargs):
        self.calls.append(('delete_webhook', kwargs))

    def get_me(self):
        self.calls.append('get_me')
        return SimpleNamespace(username='testbot', id=1)

    def infinity_polling(self, **kwargs):
        self.calls.append('polling')
        if self.on_polling:
            self.on_polling()


def build_env(bot):
    env = {
        'bot': bot,
        '_POLL_CONFLICT': threading.Event(),
        'log': logging.getLogger('test-conflict'),
        'with_retry': lambda func, **kwargs: func(),
        'apihelper': apihelper,
        'requests': requests,
        'telebot': telebot,
        'SIDE_POOL': SimpleNamespace(submit=lambda fn: None),
        '_MAIN_BOT': bot,
        '_restore_extra_bots': lambda: None,
        '_INST_USERNAMES': {},
        'setup_bot_profile': lambda: None,
        'setup_menu_button': lambda: None,
        'start_rust_download': lambda: None,
        'TELEGRAM_API_URL': '',
        'bot_status': '',
        'BOT_USERNAME': '',
        '_bot_status': SimpleNamespace(add_error=Mock()),
        'time': time,
    }
    exec(compile(module, 'app.py', 'exec'), env)
    return env


def conflict_exception(error_code=409):
    return ApiTelegramException('getUpdates', None, {
        'ok': False, 'error_code': error_code,
        'description': 'Conflict: terminated by other getUpdates request; '
                       'make sure that only one bot instance is running'})


class LogExceptionsConflictTests(unittest.TestCase):
    def test_409_stops_polling_and_sets_conflict_flag(self):
        env = build_env(FakeBot())
        handler = env['_LogExceptions']()
        self.assertFalse(handler.handle(conflict_exception()))
        self.assertTrue(env['_POLL_CONFLICT'].is_set())
        # A 409 is an external conflict, not an app error — no error counter.
        env['_bot_status'].add_error.assert_not_called()

    def test_other_api_errors_keep_the_old_behaviour(self):
        env = build_env(FakeBot())
        handler = env['_LogExceptions']()
        self.assertTrue(handler.handle(conflict_exception(error_code=400)))
        self.assertTrue(env['_bot_status'].add_error.called)
        self.assertFalse(env['_POLL_CONFLICT'].is_set())

    def test_plain_handler_errors_are_still_logged_and_handled(self):
        env = build_env(FakeBot())
        handler = env['_LogExceptions']()
        self.assertTrue(handler.handle(ValueError('boom')))
        self.assertTrue(env['_bot_status'].add_error.called)
        self.assertFalse(env['_POLL_CONFLICT'].is_set())


class CloseAllConnectionsTests(unittest.TestCase):
    def test_closes_polling_webhook_and_http_session(self):
        bot = FakeBot()
        env = build_env(bot)
        previous_session = apihelper._get_req_session()
        env['_close_all_connections']()
        # 1) the long-poll loop is stopped and the flag re-armed for restart
        self.assertEqual(bot.calls[0], 'stop_polling')
        self.assertFalse(bot._TeleBot__stop_polling.is_set())
        # 2) the webhook (and pending backlog) is dropped
        self.assertIn(('delete_webhook', {'drop_pending_updates': True}), bot.calls)
        # 3) the shared keep-alive session was replaced (old one closed)
        self.assertIsNot(apihelper._get_req_session(), previous_session)

    def test_returns_quietly_when_bot_is_missing(self):
        env = build_env(None)
        env['_close_all_connections']()  # must not raise

    def test_never_raises_when_connections_fail(self):
        class BrokenBot:
            _TeleBot__stop_polling = threading.Event()

            def stop_polling(self):
                raise RuntimeError('already dead')

            def delete_webhook(self, **kwargs):
                raise RuntimeError('no webhook for you')

        env = build_env(BrokenBot())
        env['_close_all_connections']()  # must not raise


class RunBotConflictTests(unittest.TestCase):
    def run_bot_with(self, conflict=False):
        bot = FakeBot()
        env = build_env(bot)
        if conflict:
            # what _LogExceptions.handle(409) does inside polling
            bot.on_polling = lambda: env['_POLL_CONFLICT'].set()
        sleeps = []

        def fake_sleep(seconds):
            sleeps.append(seconds)
            raise KeyboardInterrupt  # escapes run_bot's `except Exception`

        env['time'] = SimpleNamespace(sleep=fake_sleep, monotonic=time.monotonic)
        with self.assertRaises(KeyboardInterrupt):
            env['run_bot']()
        return env, bot, sleeps

    def test_409_closes_all_connections_first_then_waits_60s(self):
        env, bot, sleeps = self.run_bot_with(conflict=True)
        # connections were closed BEFORE polling started …
        self.assertEqual(bot.calls[0], 'stop_polling')
        self.assertIn(('delete_webhook', {'drop_pending_updates': True}), bot.calls)
        self.assertLess(bot.calls.index('stop_polling'), bot.calls.index('polling'))
        # … and again after the conflict, with a 60 s backoff
        self.assertEqual(bot.calls.count('stop_polling'), 2)
        self.assertEqual(sleeps, [60])
        self.assertFalse(env['_POLL_CONFLICT'].is_set())  # consumed
        self.assertIn('409', env['bot_status'])
        self.assertEqual(env['BOT_USERNAME'], 'testbot')

    def test_clean_polling_exit_keeps_the_normal_15s_restart(self):
        env, bot, sleeps = self.run_bot_with()
        self.assertEqual(sleeps, [15])
        self.assertNotIn('409', env['bot_status'])
        self.assertIn('polling', bot.calls)


if __name__ == '__main__':
    unittest.main()
