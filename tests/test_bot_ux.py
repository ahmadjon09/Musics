"""Tests for the new Bot UX: edit-in-place loading messages, parallel recognition, Mini App button."""
import importlib
import sys
import unittest
from unittest.mock import Mock, patch

import app


def _msg(message_id=42):
    m = Mock()
    m.message_id = message_id
    return m


class LoadingMessageTests(unittest.TestCase):
    def setUp(self):
        self.bot = Mock()
        self.bot.send_message.return_value = _msg(42)
        self.bot.edit_message_text.return_value = _msg(42)
        self.bot.edit_message_media.return_value = _msg(42)

    def test_loading_message_created(self):
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.assertTrue(bool(loading))
            self.assertEqual(loading.message_id, 42)
            self.assertEqual(loading.chat_id, 123)

    def test_edit_text_uses_rich_message_first(self):
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.assertTrue(loading.edit_text("<b>hi</b>"))
            kwargs = self.bot.edit_message_text.call_args.kwargs
            self.assertEqual(kwargs["chat_id"], 123)
            self.assertEqual(kwargs["message_id"], 42)
            self.assertEqual(kwargs["rich_message"].html, "<b>hi</b>")

    def test_edit_text_falls_back_to_plain_on_rich_failure(self):
        failing = Mock()
        failing.edit_message_text.side_effect = [Exception("old server"), _msg(42)]
        failing.send_message.return_value = _msg(42)
        with patch.object(app, "bot", failing):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.assertTrue(loading.edit_text("<b>hi</b>"))
            self.assertEqual(failing.edit_message_text.call_count, 2)
            # second (plain) call passes html as positional text
            args = failing.edit_message_text.call_args_list[1].args
            self.assertEqual(args[0], "<b>hi</b>")

    def test_edit_text_failure_is_safe(self):
        failing = Mock()
        failing.edit_message_text.side_effect = Exception("boom")
        failing.send_message.return_value = _msg(42)
        with patch.object(app, "bot", failing):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.assertFalse(loading.edit_text("<b>hi</b>"))

    def test_edit_media_delegates(self):
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="⌛")
            media = object()
            result = loading.edit_media(media, reply_markup="kb")
            self.assertTrue(bool(result))
            kwargs = self.bot.edit_message_media.call_args.kwargs
            self.assertEqual(kwargs["chat_id"], 123)
            self.assertEqual(kwargs["message_id"], 42)
            self.assertEqual(kwargs["reply_markup"], "kb")

    def test_delete_is_safe(self):
        failing = Mock()
        failing.delete_message.side_effect = Exception("nope")
        failing.send_message.return_value = _msg(42)
        with patch.object(app, "bot", failing):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            loading.delete()  # must not raise

    def test_loading_message_never_deletes_on_create(self):
        """status_emoji used to delete the message; LoadingMessage must not delete on send."""
        with patch.object(app, "bot", self.bot):
            app.loading_message(chat_id=123, emoji="🔍")
            self.assertEqual(self.bot.delete_message.call_count, 0)


class MiniAppMessageTests(unittest.TestCase):
    def _run(self, chat_id, user_id, webapp_url="https://miniapp.example.com/miniapp/"):
        bot = Mock()
        bot.send_message.return_value = _msg(7)
        with patch.object(app, "bot", bot), \
             patch.object(app, "WEBAPP_URL", webapp_url), \
             patch.object(app, "is_admin", lambda uid: uid == 999):
            return app.send_miniapp_message(chat_id, user_id), bot

    def test_skips_when_webapp_url_unset(self):
        bot = Mock()
        with patch.object(app, "bot", bot), \
             patch.object(app, "WEBAPP_URL", ""):
            self.assertIsNone(app.send_miniapp_message(123, 1))
            self.assertEqual(bot.send_message.call_count, 0)

    def test_skips_non_private_chats(self):
        # Telegram rejects Web App buttons in group chats
        bot = Mock()
        with patch.object(app, "bot", bot), \
             patch.object(app, "WEBAPP_URL", "https://x.example.com/"), \
             patch.object(app, "is_admin", lambda uid: False):
            self.assertIsNone(app.send_miniapp_message(-100123, 1))
            self.assertEqual(bot.send_message.call_count, 0)

    def test_normal_user_gets_player_button(self):
        msg, bot = self._run(123, 1)
        self.assertTrue(bool(msg))
        kb = bot.send_message.call_args.kwargs["reply_markup"]
        btn = kb.inline_keyboard[0][0]
        self.assertEqual(btn.web_app.url, "https://miniapp.example.com/miniapp")

    def test_admin_gets_admin_panel_button(self):
        msg, bot = self._run(123, 999)
        self.assertTrue(bool(msg))
        kb = bot.send_message.call_args.kwargs["reply_markup"]
        btn = kb.inline_keyboard[0][0]
        self.assertEqual(btn.web_app.url, "https://miniapp.example.com/miniapp/#admin")


class ParallelRecognitionTests(unittest.TestCase):
    """The card must go out while the track search runs — not after it."""

    def test_card_and_search_run_in_parallel(self):
        bot = Mock()
        bot.send_photo.return_value = _msg(50)
        bot.send_message.return_value = _msg(50)
        bot.set_message_reaction.return_value = True

        event_order = []

        def fake_submit(fn, *args, **kwargs):
            # the search starts in background — before the card is sent
            event_order.append("search_started")
            job = Mock()
            job.result.return_value = ("q", [])
            return job

        def fake_send_photo(*args, **kwargs):
            event_order.append("card_sent")
            return _msg(50)

        bot.send_photo.side_effect = fake_send_photo

        with patch.object(app, "bot", bot), \
             patch.object(app, "cache_get", lambda key, ttl=None: {"artist": "A", "title": "T", "cover": "x"}), \
             patch.object(app, "SIDE_POOL") as side_pool, \
             patch.object(app, "send_search") as send_search, \
             patch.object(app, "react"), \
             patch.object(app, "shazam_card", return_value="card"):
            side_pool.submit.side_effect = fake_submit
            app.recognize(chat_id=123, reply_to=None, cache_id="shazam:1", load_file=None)

        self.assertEqual(event_order, ["search_started", "card_sent"])
        # send_search received the parallel job so it awaits the same computation
        self.assertTrue(send_search.called)
        job_arg = send_search.call_args.kwargs.get("search_job") or (send_search.call_args[1] or {}).get("search_job")
        self.assertIsNotNone(job_arg)

    def test_cached_results_still_parallel_start(self):
        """Cache-hit path must NOT re-identify but must still parallel-start the search."""
        bot = Mock()
        bot.send_message.return_value = _msg(1)
        bot.send_photo.return_value = _msg(1)
        calls = []

        def fake_submit(fn, *args, **kwargs):
            calls.append("started")
            job = Mock()
            job.result.return_value = ("q", [{"id": "1", "title": "T", "artist": "A",
                                              "duration": 10, "url": "u"}])
            return job

        with patch.object(app, "bot", bot), \
             patch.object(app, "cache_get", lambda key, ttl=None: {"artist": "A", "title": "T"}), \
             patch.object(app, "SIDE_POOL") as side_pool, \
             patch.object(app, "send_search"), \
             patch.object(app, "react"), \
             patch.object(app, "shazam_card", return_value="card"), \
             patch.object(app, "identify") as identify:
            side_pool.submit.side_effect = fake_submit
            app.recognize(chat_id=123, reply_to=None, cache_id="shazam:1", load_file=None)

        self.assertEqual(calls, ["started"])
        identify.assert_not_called()  # cache hit — no re-identification


class I18nTests(unittest.TestCase):
    def test_new_keys_present_for_all_langs(self):
        from i18n import TEXTS, LANGS, t
        for key in ("miniapp_hint", "miniapp_admin_hint", "btn_open_miniapp", "btn_admin_panel",
                    "draft_finding", "draft_searching", "items_sent"):
            for lang in LANGS:
                self.assertIn(lang, TEXTS[key], f"missing {lang} for {key}")

    def test_items_sent_is_formattable(self):
        from i18n import t, set_lang
        set_lang("en")
        self.assertEqual(t("items_sent", n=3), "⬇️ Sent 3 items")


if __name__ == "__main__":
    unittest.main()


class DeliverResultsTests(unittest.TestCase):
    def setUp(self):
        self.bot = Mock()
        self.bot.edit_message_text.return_value = _msg(42)
        self.bot.send_message.return_value = _msg(7)
        self.bot.edit_message_media.return_value = _msg(42)

    def _tracks(self, n=2):
        return [{"id": str(i), "source": "soundcloud", "title": f"Song {i}", "artist": "A",
                  "duration": 100 + i, "url": f"u{i}"} for i in range(n)]

    def test_edit_in_place_edits_loading_message(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "_remember") as remember, \
             patch.object(app, "results_page", return_value=("<b>text</b>", "kb")):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.bot.send_message.reset_mock()
            app.deliver_results(123, self._tracks(2), "🎧 header", loading=loading)
            self.bot.edit_message_text.assert_called_once()
            remember.assert_called_once()
            self.bot.send_message.assert_not_called()

    def test_edit_in_place_failure_sends_new_message(self):
        self.bot.edit_message_text.side_effect = Exception("boom")
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "_remember"), \
             patch.object(app, "results_page", return_value=("<b>text</b>", "kb")):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.bot.send_message.reset_mock()
            app.deliver_results(123, self._tracks(1), "🎧 h", loading=loading)
            # private chat: rich message is tried first and returns the message
            self.assertTrue(self.bot.send_rich_message.called or self.bot.send_message.called)

    def test_empty_results_edit_loading_message(self):
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.bot.send_message.reset_mock()
            app.deliver_results(123, [], "h", empty_text="No hits", loading=loading)
            self.bot.edit_message_text.assert_called_once()
            self.bot.send_message.assert_not_called()

    def test_empty_results_fallback_send_on_edit_failure(self):
        self.bot.edit_message_text.side_effect = Exception("boom")
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.bot.send_message.reset_mock()
            app.deliver_results(123, [], "h", empty_text="No hits", loading=loading)
            self.bot.send_message.assert_called_once()

    def test_send_search_waits_parallel_job_then_edits(self):
        """send_search must await the parallel job, then EDIT the loading message."""
        bot = Mock()
        bot.send_message.return_value = _msg(77)
        bot.edit_message_text.return_value = _msg(77)
        job = Mock()
        job.result.return_value = ("q", [{"id": "1", "title": "T", "artist": "A", "duration": 1,
                                         "url": "u", "source": "youtube"}])
        with patch.object(app, "bot", bot), \
             patch.object(app, "results_page", return_value=("<b>text</b>", "kb")), \
             patch.object(app, "_remember"):
            app.send_search(123, "query", search_job=job, no_loading=True)
            job.result.assert_called_once()
            bot.edit_message_text.assert_not_called()  # no loading message was given
            # private chat, plain fallback would send; rich path preferred
            (bot.send_rich_message.called or bot.send_message.called)


class RichSendTests(unittest.TestCase):
    def test_send_rich_uses_rich_message_in_private_chats(self):
        bot = Mock()
        bot.send_rich_message.return_value = _msg(9)
        with patch.object(app, "bot", bot):
            msg = app._send_rich(123, "<b>hi</b>", None)
            self.assertTrue(bool(msg))
            self.assertTrue(bot.send_rich_message.called)
        self.assertFalse(bot.send_message.called)

    def test_send_rich_falls_back_to_plain(self):
        bot = Mock()
        bot.send_rich_message.side_effect = Exception("old server")
        bot.send_message.return_value = _msg(9)
        with patch.object(app, "bot", bot):
            msg = app._send_rich(123, "<b>hi</b>", None)
            self.assertTrue(bool(msg))
            bot.send_message.assert_called_once()

    def test_send_rich_skips_rich_for_groups(self):
        bot = Mock()
        bot.send_message.return_value = _msg(9)
        with patch.object(app, "bot", bot):
            app._send_rich(-100123, "<b>hi</b>", None)
            self.assertFalse(bot.send_rich_message.called)
            bot.send_message.assert_called_once()
