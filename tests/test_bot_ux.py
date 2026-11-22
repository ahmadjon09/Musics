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

    def test_edit_text_uses_classic_html_edit(self):
        # The track list is built from raw \n line breaks — classic HTML parse mode is the
        # only path that preserves them (rich messages render structured blocks and collapse
        # the newline-joined list into one run-on paragraph).
        with patch.object(app, "bot", self.bot):
            loading = app.loading_message(chat_id=123, emoji="🔍")
            self.assertTrue(loading.edit_text("<b>hi</b>"))
            args = self.bot.edit_message_text.call_args.args
            kwargs = self.bot.edit_message_text.call_args.kwargs
            self.assertEqual(args[0], "<b>hi</b>")
            self.assertEqual(args[1], 123)
            self.assertEqual(args[2], 42)
            self.assertEqual(kwargs.get("reply_markup"), None)
            self.assertNotIn("rich_message", kwargs)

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
            # edit failed -> a fresh classic message is sent
            self.bot.send_message.assert_called_once()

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
            bot.send_message.assert_called_once()  # fresh classic message, no rich send


class ResultsSendTests(unittest.TestCase):
    """The track list goes out over the classic plain path — rich messages are not used
    for structured multi-line content (they collapse newline-joined text into one block)."""

    def setUp(self):
        self.bot = Mock()
        self.bot.send_message.return_value = _msg(9)
        self.bot.edit_message_text.return_value = _msg(42)

    def test_results_send_via_classic_message(self):
        from unittest.mock import patch
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "results_page", return_value=("<b>text</b>\n1. <b>A</b>  <code>1:23</code>", "kb")):
            msg = app.deliver_results(123, [{"id": "1", "title": "A", "artist": "B",
                                              "duration": 83, "url": "u", "source": "soundcloud"}],
                                      "🎧 h")
            self.bot.send_message.assert_called_once()
            args, kwargs = self.bot.send_message.call_args
            self.assertEqual(args[0], 123)
            self.assertEqual(args[1], "<b>text</b>\n1. <b>A</b>  <code>1:23</code>")
            self.assertEqual(kwargs["reply_markup"], "kb")
            self.assertFalse(hasattr(self.bot, "send_rich_message") and self.bot.send_rich_message.called)

    def test_stream_draft_is_the_only_rich_path(self):
        """Private-chat progress drafts still use sendRichMessageDraft (ephemeral)."""
        bot = Mock()
        with patch.object(app, "bot", bot):
            self.assertTrue(app.stream_draft(123, 12345, "searching"))
            self.assertTrue(bot.send_rich_message_draft.called)
            args = bot.send_rich_message_draft.call_args.args
            self.assertEqual(args[0], 123)
            self.assertEqual(args[1], 12345)
            self.assertIn("searching", args[2].html)


class RichHelpTests(unittest.TestCase):
    """/help goes out as a rich message with buttons inside in private chats."""

    def setUp(self):
        self.bot = Mock()
        self.bot.send_rich_message.return_value = _msg(7)
        self.bot.send_message.return_value = _msg(8)

    def _handler_message(self, chat_id=123, user_id=1):
        msg = Mock()
        msg.chat = Mock(id=chat_id)
        msg.from_user = Mock(id=user_id)
        msg.message_id = 10
        return msg

    def test_private_chat_rich_message_has_buttons_inside(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "WEBAPP_URL", "https://miniapp.example.com/miniapp/"), \
             patch.object(app, "is_admin", lambda uid: False):
            msg = app.send_rich_help(123, user_id=1)
            self.assertTrue(bool(msg))
            self.bot.send_rich_message.assert_called_once()
            html_arg = self.bot.send_rich_message.call_args.args[1].html
            # buttons embedded inside the body — not a reply_markup
            self.assertNotIn("reply_markup", self.bot.send_rich_message.call_args.kwargs)
            self.assertIn('<tg-button-row align="center">', html_arg)
            self.assertIn('<tg-button type="switch_inline_query_current_chat">', html_arg)
            self.assertIn('<tg-button type="switch_inline_query" query="">', html_arg)
            self.assertIn('<tg-button type="callback_data" data="langmenu">', html_arg)
            self.assertIn('<tg-button type="web_app" style="success" url="https://miniapp.example.com/miniapp">', html_arg)
            self.assertEqual(self.bot.send_message.call_count, 0)

    def test_rich_html_keeps_no_newlines(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "WEBAPP_URL", ""):
            html_arg = app.help_rich_html(1)
            self.assertNotIn("\n", html_arg)
            self.assertIn("<br>", html_arg)
            self.assertIn('<blockquote expandable>', html_arg)

    def test_admin_gets_admin_panel_url_and_text(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "WEBAPP_URL", "https://miniapp.example.com/miniapp/"), \
             patch.object(app, "is_admin", lambda uid: True):
            html_arg = app.help_rich_html(user_id=7)
            self.assertIn('url="https://miniapp.example.com/miniapp/#admin"', html_arg)
            self.assertIn('📊 Open Admin Panel', html_arg)

    def test_non_private_chat_never_touches_rich(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "WEBAPP_URL", "https://miniapp.example.com/miniapp/"):
            self.assertFalse(app.send_rich_help(-100123, user_id=1))
            self.bot.send_rich_message.assert_not_called()
            self.bot.send_message.assert_not_called()

    def test_rich_rejection_falls_back_to_classic(self):
        failing = Mock()
        failing.send_rich_message.side_effect = Exception("400 bad html")
        failing.send_message.return_value = _msg(8)
        with patch.object(app, "bot", failing), \
             patch.object(app, "WEBAPP_URL", "https://miniapp.example.com/miniapp/"):
            self.assertFalse(app.send_rich_help(123, user_id=1))
            app.send_classic_help(123)
            failing.send_rich_message.assert_called_once()
            failing.send_message.assert_called_once()
            kb = failing.send_message.call_args.kwargs["reply_markup"]
            self.assertIn("langmenu", str(kb.to_dict()))

    def test_classic_help_sends_keyboard_with_langmenu_button(self):
        with patch.object(app, "bot", self.bot):
            app.send_classic_help(123)
            self.bot.send_message.assert_called_once()
            kb = self.bot.send_message.call_args.kwargs["reply_markup"]
            self.assertIn("langmenu", str(kb.to_dict()))
            self.assertNotIn("web_app", str(kb.to_dict()))

    def test_webapp_button_absent_when_url_unset(self):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "WEBAPP_URL", ""):
            html_arg = app.help_rich_html(user_id=1)
            self.assertNotIn("<tg-button type=\"web_app\"", html_arg)
            self.assertIn('<tg-button-row align="center">', html_arg)


class SearchPhaseDraftTests(unittest.TestCase):
    """The search phase in recognition streams rich drafts too (private chats)."""

    def setUp(self):
        self.bot = Mock()
        self.bot.send_rich_message_draft.return_value = True
        self.bot.edit_message_text.return_value = _msg(1)
        self.bot.send_message.return_value = _msg(9)

    def _run_search(self, draft_id):
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "send_search") as send_search:
            # simulate the parallel-search await path
            pass

    def test_send_search_streams_draft_at_search_start(self):
        tracks = [{"id": "1", "source": "soundcloud", "title": "A", "artist": "B",
                   "duration": 83, "url": "u"}]
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "search_tracks", return_value=tracks), \
             patch.object(app, "is_private", return_value=True), \
             patch.object(app, "deliver_results") as deliver:
            app.send_search(123, "q", draft_id=777)
            self.assertTrue(self.bot.send_rich_message_draft.called)
            args = self.bot.send_rich_message_draft.call_args.args
            self.assertEqual(args[0], 123)
            self.assertEqual(args[1], 777)
            deliver.assert_called_once()

    def test_no_draft_without_draft_id_or_non_private(self):
        tracks = [{"id": "1", "source": "soundcloud", "title": "A", "artist": "B",
                   "duration": 83, "url": "u"}]
        with patch.object(app, "bot", self.bot), \
             patch.object(app, "search_tracks", return_value=tracks), \
             patch.object(app, "is_private", return_value=True), \
             patch.object(app, "deliver_results"):
            app.send_search(123, "q")  # no draft_id
            self.bot.send_rich_message_draft.assert_not_called()

    def test_recognition_passes_draft_id_to_send_search(self):
        bot = Mock()
        bot.send_photo.return_value = _msg(50)
        bot.send_message.return_value = _msg(50)
        bot.set_message_reaction.return_value = True

        def fake_submit(fn, *args, **kwargs):
            job = Mock()
            job.result.return_value = ("q", [{"id": "1", "title": "T", "artist": "A",
                                              "duration": 10, "url": "u"}])
            return job

        with patch.object(app, "bot", bot), \
             patch.object(app, "cache_get", lambda key, ttl=None: {"artist": "A", "title": "T", "cover": "x"}), \
             patch.object(app, "SIDE_POOL") as side_pool, \
             patch.object(app, "send_search") as send_search, \
             patch.object(app, "react"), \
             patch.object(app, "shazam_card", return_value="card"), \
             patch.object(app, "is_private", return_value=True):
            side_pool.submit.side_effect = fake_submit
            bot.send_rich_message_draft.return_value = True
            app.recognize(chat_id=123, reply_to=None, cache_id="shazam:1", load_file=None)

        kwargs = send_search.call_args.kwargs
        self.assertIsNotNone(kwargs["draft_id"])
        self.assertTrue(kwargs["no_loading"])
