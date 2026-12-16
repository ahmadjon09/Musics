"""The /help inline-keyboard menu: section buttons, section text, callbacks."""
import unittest
from unittest.mock import Mock, patch

import app
from i18n import LANGS, TEXTS, set_lang, t


def _callback(call_data="help:search", message_id=42, chat_id=123):
    call = Mock()
    call.data = call_data
    call.message = Mock()
    call.message.chat.id = chat_id
    call.message.message_id = message_id
    return call


class HelpKeyboardTests(unittest.TestCase):
    def test_menu_keyboard_has_four_section_buttons(self):
        kb = app.help_menu_keyboard()
        callback_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        for section in app.HELP_SECTIONS:
            self.assertIn(f"help:{section}", callback_data)
        # utilities stay reachable from the menu
        self.assertIn("langmenu", callback_data)

    def test_menu_keyboard_section_labels_come_from_i18n(self):
        set_lang("uz")
        kb = app.help_menu_keyboard()
        labels = [btn.text for row in kb.inline_keyboard for btn in row]
        self.assertIn(TEXTS["btn_help_search"]["uz"], labels)
        self.assertIn(TEXTS["btn_help_download"]["uz"], labels)
        set_lang("en")

    def test_section_keyboard_offers_back_and_all_sections(self):
        kb = app.help_section_keyboard("download")
        callback_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("help:back", callback_data)
        for section in app.HELP_SECTIONS:
            self.assertIn(f"help:{section}", callback_data)

    def test_every_section_button_is_within_the_64_byte_limit(self):
        for section in app.HELP_SECTIONS:
            self.assertLessEqual(len(f"help:{section}".encode()), 64)


class HelpSectionTextTests(unittest.TestCase):
    def test_section_text_returns_the_section_body(self):
        set_lang("en")
        self.assertIn("Music search", app.help_section_text("search"))
        self.assertIn("Story", app.help_section_text("download"))
        self.assertIn("/search", app.help_section_text("commands"))
        self.assertIn("support", app.help_section_text("support").lower())

    def test_unknown_section_falls_back_to_the_menu(self):
        set_lang("en")
        self.assertEqual(app.help_section_text(None), app.help_section_text("bogus"))

    def test_section_text_is_html_safe_and_formattable(self):
        for lang in LANGS:
            set_lang(lang)
            for section in list(app.HELP_SECTIONS) + [None]:
                text = app.help_section_text(section)  # would raise on a bad {…} field
                self.assertTrue(text.strip())

    def test_all_help_keys_exist_in_every_language(self):
        keys = ["help_menu", "btn_help_search", "btn_help_download", "btn_help_commands",
                "btn_help_support", "btn_help_back", "help_body_search", "help_body_download",
                "help_body_commands", "help_body_support", "err_timeout", "err_story_login"]
        for key in keys:
            for lang in LANGS:
                self.assertIn(lang, TEXTS[key], f"missing {lang} for {key}")


class ShowHelpSectionTests(unittest.TestCase):
    """Pressing a section button edits the help message in place."""

    def setUp(self):
        self.bot = Mock()
        self.bot.edit_message_text.return_value = Mock(message_id=42)
        self.bot.send_message.return_value = Mock(message_id=43)

    def test_section_callback_edits_the_message(self):
        with patch.object(app, "bot", self.bot):
            app.show_help_section(_callback("help:download"), "download")
        self.bot.edit_message_text.assert_called_once()
        args, kwargs = self.bot.edit_message_text.call_args
        self.assertIn("Video/Story", args[0])
        kb = kwargs["reply_markup"]
        callback_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("help:back", callback_data)

    def test_back_returns_to_the_menu(self):
        with patch.object(app, "bot", self.bot):
            app.show_help_section(_callback("help:back"), "back")
        args, kwargs = self.bot.edit_message_text.call_args
        self.assertIn("Help", args[0])
        callback_data = [btn.callback_data for row in kwargs["reply_markup"].inline_keyboard
                         for btn in row]
        self.assertIn("help:search", callback_data)

    def test_failed_edit_sends_a_fresh_message(self):
        self.bot.edit_message_text.side_effect = Exception("message too old")
        with patch.object(app, "bot", self.bot):
            app.show_help_section(_callback("help:search"), "search")
        self.bot.edit_message_text.assert_called_once()
        self.bot.send_message.assert_called_once()
        kwargs = self.bot.send_message.call_args.kwargs
        self.assertIn("help:search",
                      [btn.callback_data for row in kwargs["reply_markup"].inline_keyboard
                       for btn in row])

    def test_send_failure_is_swallowed(self):
        self.bot.edit_message_text.side_effect = Exception("gone")
        self.bot.send_message.side_effect = Exception("gone too")
        with patch.object(app, "bot", self.bot):
            app.show_help_section(_callback("help:support"), "support")  # must not raise


class HelpMenuSendTests(unittest.TestCase):
    def test_help_menu_message_is_html_with_inline_keyboard(self):
        # /help sends exactly this pair (see cmd_help in app.py)
        text = app.help_section_text(None)
        kb = app.help_menu_keyboard()
        self.assertTrue(text.startswith("<b>"))
        self.assertTrue(kb.inline_keyboard)
        # the landing message is short — sections carry the details
        self.assertLess(len(text), 900)


if __name__ == "__main__":
    unittest.main()
