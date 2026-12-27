"""Extra bots over the shared webhook: registration, dispatch routing,
the current-bot proxy, and the /admin token flow."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app


class _FakeMetaStore:
    def __init__(self):
        self.meta = {}

    def get_meta(self, key):
        return self.meta.get(key)

    def set_meta(self, key, value):
        self.meta[key] = value

    def delete_meta(self, key):
        self.meta.pop(key, None)


def _fake_instance(bot_id=777, username="newbot"):
    inst = Mock()
    inst.get_me.return_value = SimpleNamespace(id=bot_id, username=username)
    return inst


class RegisterExtraBotTests(unittest.TestCase):
    def setUp(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()
        self.store = _FakeMetaStore()
        self.instance = _fake_instance()

    def tearDown(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()

    def _register(self, token="123456:" + "A" * 35):
        with patch.object(app, "store", self.store), \
                patch.object(app, "_make_extra_bot", return_value=self.instance), \
                patch.object(app, "_webhook_base", return_value="https://space.example"), \
                patch.object(app, "_register_handlers") as reg, \
                patch.object(app, "setup_bot_profile"):
            result = app.register_extra_bot(token, added_by=42)
        return result, reg

    def test_registers_webhook_persists_and_returns_identity(self):
        (bot_id, username), reg = self._register()
        self.assertEqual((bot_id, username), (777, "newbot"))
        reg.assert_called_once_with(self.instance)
        entry = app._MULTIBOTS[777]
        self.assertEqual(entry["username"], "newbot")
        self.assertEqual(entry["added_by"], 42)
        self.assertEqual(len(entry["secret"]), 32)
        kwargs = self.instance.set_webhook.call_args.kwargs
        self.assertEqual(kwargs["url"], "https://space.example/tgw/777")
        self.assertEqual(kwargs["secret_token"], entry["secret"])
        # persisted in meta for the next restart (never kv-purged)
        self.assertEqual(self.store.meta["multibots"]["777"]["token"],
                         "123456:" + "A" * 35)

    def test_duplicate_rejected(self):
        self._register()
        with patch.object(app, "store", self.store), \
                patch.object(app, "_make_extra_bot", return_value=self.instance), \
                patch.object(app, "_webhook_base", return_value="https://space.example"), \
                patch.object(app, "_register_handlers"), \
                patch.object(app, "setup_bot_profile"):
            with self.assertRaises(ValueError):
                app.register_extra_bot("123456:" + "A" * 35)
        self.assertEqual(len(app._MULTIBOTS), 1)

    def test_bad_token_rejected(self):
        bad = _fake_instance()
        bad.get_me.side_effect = Exception("401 Unauthorized")
        with patch.object(app, "_make_extra_bot", return_value=bad), \
                patch.object(app, "_webhook_base", return_value="https://space.example"):
            with self.assertRaises(ValueError):
                app.register_extra_bot("999999:" + "B" * 35)
        self.assertEqual(app._MULTIBOTS, {})

    def test_remove_drops_webhook_and_registry(self):
        self._register()
        with patch.object(app, "store", self.store):
            entry = app.remove_extra_bot(777)
        self.assertEqual(entry["username"], "newbot")
        self.instance.delete_webhook.assert_called_once()
        self.assertEqual(app._MULTIBOTS, {})
        self.assertEqual(self.store.meta["multibots"], {})
        with patch.object(app, "store", self.store):
            self.assertIsNone(app.remove_extra_bot(777))


class WebhookEndpointTests(unittest.TestCase):
    def setUp(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()
        self.instance = _fake_instance()
        app._MULTIBOTS[777] = {"token": "t", "username": "newbot",
                               "secret": "s3cr3t", "added_by": 1, "ts": 1}
        app._EXTRA_BOTS[777] = self.instance
        self.seen_current = []
        self.updates = None

        def fake_process(updates):
            self.seen_current.append(app._current_bot.get())
            self.updates = updates

        self.instance.process_new_updates.side_effect = fake_process

    def tearDown(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()

    @staticmethod
    def _request(bot_id="777", secret="s3cr3t", body=b'{"update_id": 5}'):
        async def _body():
            return body

        return SimpleNamespace(
            path_params={"bot_id": bot_id},
            headers={"x-telegram-bot-api-secret-token": secret},
            body=_body)

    def test_unknown_bot_404_and_bad_secret_403(self):
        resp = asyncio.run(app._webhook_endpoint(self._request(bot_id="999")))
        self.assertEqual(resp.status_code, 404)
        resp = asyncio.run(app._webhook_endpoint(self._request(secret="wrong")))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.seen_current, [])

    def test_dispatch_sets_current_bot_and_acks(self):
        submitted = []
        with patch.object(app.WEBHOOK_POOL, "submit",
                          side_effect=lambda fn, *a: submitted.append((fn, a))):
            resp = asyncio.run(app._webhook_endpoint(self._request()))
        self.assertEqual(resp.status_code, 200)  # acked before handlers run
        (fn, args), = submitted
        self.assertIs(args[0], self.instance)
        self.assertEqual(args[1].update_id, 5)
        fn(*args)  # run the dispatched job exactly like the pool would
        self.assertEqual(self.seen_current, [self.instance])
        self.assertEqual(self.updates[0].update_id, 5)


class BotProxyTests(unittest.TestCase):
    def test_forwards_to_context_bot_else_main(self):
        main_fake, extra_fake = Mock(), Mock()
        main_fake.send_message.return_value = "main"
        extra_fake.send_message.return_value = "extra"
        with patch.object(app, "_MAIN_BOT", main_fake):
            self.assertEqual(app.bot.send_message(1, "x"), "main")
            token = app._current_bot.set(extra_fake)
            try:
                self.assertTrue(bool(app.bot))
                self.assertEqual(app.bot.send_message(1, "x"), "extra")
            finally:
                app._current_bot.reset(token)
        extra_fake.send_message.assert_called_once_with(1, "x")
        main_fake.send_message.assert_called_once_with(1, "x")


class AdminTokenFlowTests(unittest.TestCase):
    @staticmethod
    def _message(user_id=42, text="111111:" + "C" * 35):
        return SimpleNamespace(from_user=SimpleNamespace(id=user_id),
                               chat=SimpleNamespace(id=555), message_id=9, text=text)

    def test_admin_token_consumed_and_connected(self):
        bot = Mock()
        with patch.object(app, "bot", bot), \
                patch.object(app, "is_admin", lambda uid: uid == 42), \
                patch.object(app, "cache_get", return_value=1), \
                patch.object(app.store, "delete"), \
                patch.object(app, "register_extra_bot",
                             return_value=(777, "newbot")) as register:
            self.assertTrue(app._consume_add_bot_token(self._message()))
        register.assert_called_once_with("111111:" + "C" * 35, added_by=42)
        bot.delete_message.assert_called_once_with(555, 9)  # token wiped from chat
        bot.send_message.assert_called_once()

    def test_non_admin_or_no_pending_state_ignored(self):
        with patch.object(app, "is_admin", lambda uid: False), \
                patch.object(app, "register_extra_bot") as register:
            self.assertFalse(app._consume_add_bot_token(self._message()))
        register.assert_not_called()
        with patch.object(app, "is_admin", lambda uid: True), \
                patch.object(app, "cache_get", return_value=None), \
                patch.object(app, "register_extra_bot") as register:
            self.assertFalse(app._consume_add_bot_token(self._message()))
        register.assert_not_called()

    def test_panel_status_callback_edits_message(self):
        bot = Mock()
        call = SimpleNamespace(from_user=SimpleNamespace(id=42))
        with patch.object(app, "bot", bot), \
                patch.object(app, "is_admin", lambda uid: True):
            app._admin_panel_callback(call, 555, 9, "status")
        bot.edit_message_text.assert_called_once()
        text = bot.edit_message_text.call_args.args[0]
        self.assertIn("Cobalt", text)


class WebhookBaseTests(unittest.TestCase):
    def test_space_id_derivation_takes_last_two_segments(self):
        import os
        with patch.object(app, "WEBHOOK_PUBLIC_URL", ""), \
                patch.dict(os.environ, {"SPACE_ID": "owner/my_space_name"}):
            self.assertEqual(app._webhook_base(), "https://owner-my-space-name.hf.space")
        with patch.object(app, "WEBHOOK_PUBLIC_URL", ""), \
                patch.dict(os.environ, {"SPACE_ID": "spaces/owner/name"}):
            self.assertEqual(app._webhook_base(), "https://owner-name.hf.space")

    def test_explicit_public_url_wins(self):
        with patch.object(app, "WEBHOOK_PUBLIC_URL", "https://custom.example"):
            self.assertEqual(app._webhook_base(), "https://custom.example")


class WebhookHealthTests(unittest.TestCase):
    def tearDown(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()

    @staticmethod
    def _get(bot_id):
        return SimpleNamespace(path_params={"bot_id": bot_id})

    def test_known_bot_200_unknown_404(self):
        app._MULTIBOTS[777] = {"username": "newbot"}
        resp = asyncio.run(app._webhook_health(self._get("777")))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"newbot", resp.body)
        resp = asyncio.run(app._webhook_health(self._get("999")))
        self.assertEqual(resp.status_code, 404)


class WebhookDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()
        self.instance = _fake_instance()
        app._MULTIBOTS[777] = {"token": "t", "username": "newbot",
                               "secret": "s3cr3t", "added_by": 1, "ts": 1}
        app._EXTRA_BOTS[777] = self.instance

    def tearDown(self):
        app._MULTIBOTS.clear()
        app._EXTRA_BOTS.clear()

    def test_info_text_shows_telegram_side_error_and_pending(self):
        self.instance.get_webhook_info.return_value = SimpleNamespace(
            url="https://space.example/tgw/777", pending_update_count=5,
            last_error_message="Wrong response from the webhook: 502",
            last_error_date=1798000000)
        with patch.object(app, "_webhook_url", return_value="https://space.example/tgw/777"):
            text = app._webhook_info_text()
        self.assertIn("502", text)
        self.assertIn("5", text)
        self.assertIn("newbot", text)

    def test_reassert_resets_webhook_with_stored_secret(self):
        with patch.object(app, "_webhook_url", return_value="https://space.example/tgw/777"):
            self.assertTrue(app._reassert_webhook(777))
        kwargs = self.instance.set_webhook.call_args.kwargs
        self.assertEqual(kwargs["secret_token"], "s3cr3t")
        self.assertFalse(kwargs["drop_pending_updates"])
        self.assertFalse(app._reassert_webhook(999))


class ParentAppTests(unittest.TestCase):
    """The served app is built by us now (webhook + miniapp first,
    Gradio last) — mounts onto a launched demo.app proved unreliable
    on the Space (Telegram saw 405 / no delivery at all)."""

    def test_webhook_reached_before_gradio_catchall(self):
        from starlette.testclient import TestClient
        parent = app._build_parent_app()
        client = TestClient(parent, raise_server_exceptions=False)
        # Unknown bot: OUR webhook app answers 404 (never Gradio's 405).
        resp = client.post("/tgw/999999", json={"update_id": 1},
                           headers={"x-telegram-bot-api-secret-token": "x"})
        self.assertEqual(resp.status_code, 404)
        # Gradio placeholder still served at the root.
        self.assertEqual(client.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
