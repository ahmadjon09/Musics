"""Cool-tools tests: audio effects, sticker/GIF conversion argv contracts,
/circle waiting mode, /info card, /qr PNG, coin flip."""

import shutil
import struct
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
import audio_effects
import circle_video
import sticker


def _fake_ffmpeg(module):
    """Patch module.shutil.which + subprocess.run: capture argv, write output."""
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        with open(cmd[-1], "wb") as f:
            f.write(b"out-bytes")
        return subprocess.CompletedProcess(cmd, 0)

    return captured, fake_run


class AudioEffectsTests(unittest.TestCase):
    def _run_effect(self, effect):
        captured, fake_run = _fake_ffmpeg(audio_effects)
        ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
        with patch.object(audio_effects.shutil, "which", return_value=ffmpeg), \
                patch.object(audio_effects.subprocess, "run", fake_run):
            out = audio_effects.apply_effect(b"audio-bytes", effect)
        self.assertEqual(out, b"out-bytes")
        return captured["cmd"]

    def test_slow_is_pitch_down_plus_reverb(self):
        cmd = self._run_effect("slow")
        chain = cmd[cmd.index("-af") + 1]
        self.assertIn("asetrate=40800", chain)
        self.assertIn("aecho=", chain)
        self.assertIn("-vn", cmd)

    def test_nightcore_is_speed_pitch_up(self):
        cmd = self._run_effect("nightcore")
        self.assertIn("asetrate=60000", cmd[cmd.index("-af") + 1])

    def test_bass_boost_filter(self):
        cmd = self._run_effect("bass")
        self.assertIn("bass=g=16", cmd[cmd.index("-af") + 1])

    def test_unknown_effect_rejected(self):
        with self.assertRaises(audio_effects.EffectError):
            audio_effects.apply_effect(b"x", "vapor")

    def test_missing_ffmpeg_rejected(self):
        with patch.object(audio_effects.shutil, "which", return_value=None):
            with self.assertRaises(audio_effects.EffectError):
                audio_effects.apply_effect(b"x", "bass")


class StickerTests(unittest.TestCase):
    def _make(self, is_video):
        captured, fake_run = _fake_ffmpeg(sticker)
        ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
        with patch.object(sticker.shutil, "which", return_value=ffmpeg), \
                patch.object(sticker.subprocess, "run", fake_run):
            out = sticker.make_sticker(b"media-bytes", is_video=is_video)
        self.assertEqual(out, b"out-bytes")
        return captured["cmd"]

    def test_photo_sticker_single_frame(self):
        cmd = self._make(is_video=False)
        self.assertIn("libwebp", cmd)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "1")
        self.assertIn("pad=512:512", cmd[cmd.index("-vf") + 1])

    def test_video_sticker_animated_3s(self):
        cmd = self._make(is_video=True)
        self.assertEqual(cmd[cmd.index("-t") + 1], "3")
        self.assertIn("-loop", cmd)
        self.assertNotIn("-frames:v", cmd)
        self.assertTrue(cmd[cmd.index("-vf") + 1].startswith("fps=15,"))


class GifTests(unittest.TestCase):
    def test_gif_command_shape(self):
        captured, fake_run = _fake_ffmpeg(circle_video)
        ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
        with patch.object(circle_video.shutil, "which", return_value=ffmpeg), \
                patch.object(circle_video.subprocess, "run", fake_run):
            out = circle_video.make_gif(b"video-bytes")
        self.assertEqual(out, b"out-bytes")
        cmd = captured["cmd"]
        self.assertEqual(cmd[cmd.index("-t") + 1], "10")
        self.assertEqual(cmd[cmd.index("-loop") + 1], "0")
        vf = cmd[cmd.index("-vf") + 1]
        self.assertIn("palettegen", vf)
        self.assertIn("paletteuse", vf)
        self.assertTrue(cmd[-1].endswith(".gif"))


def _media_message(**kwargs):
    base = {"photo": None, "video": None, "video_note": None, "animation": None,
            "audio": None, "voice": None, "document": None}
    base.update(kwargs)
    return SimpleNamespace(**base)


def _file(fid="F1", **kwargs):
    return SimpleNamespace(file_id=fid, file_size=1000, **kwargs)


class ReplyMediaTests(unittest.TestCase):
    def test_photo_picks_largest(self):
        small, big = _file("s"), _file("b")
        obj, kind = app._reply_media(_media_message(photo=[small, big]))
        self.assertEqual((obj.file_id, kind), ("b", "photo"))

    def test_video_animation_audio_voice(self):
        self.assertEqual(app._reply_media(_media_message(video=_file()))[1], "video")
        self.assertEqual(app._reply_media(_media_message(video_note=_file()))[1], "video")
        self.assertEqual(app._reply_media(_media_message(animation=_file()))[1], "animation")
        self.assertEqual(app._reply_media(_media_message(audio=_file()))[1], "audio")
        self.assertEqual(app._reply_media(_media_message(voice=_file()))[1], "voice")

    def test_document_by_mime(self):
        doc = _file(mime_type="video/mp4")
        self.assertEqual(app._reply_media(_media_message(document=doc))[1], "video")
        doc = _file(mime_type="application/pdf")
        self.assertEqual(app._reply_media(_media_message(document=doc)), (None, None))

    def test_none_and_text(self):
        self.assertEqual(app._reply_media(None), (None, None))
        self.assertEqual(app._reply_media(_media_message()), (None, None))


class CircleWaitTests(unittest.TestCase):
    def setUp(self):
        self.store_data = {}
        self.deleted = []
        def fake_delete(key):
            self.deleted.append(key)
            self.store_data.pop(key, None)

        fake_store = SimpleNamespace(delete=fake_delete)

        def fake_get(key, ttl=None):
            return self.store_data.get(key)

        def fake_set(key, value):
            self.store_data[key] = value

        self._patches = [
            patch.object(app, "cache_get", fake_get),
            patch.object(app, "cache_set", fake_set),
            patch.object(app, "store", fake_store),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def test_arm_then_waiting_then_consume_once(self):
        self.assertFalse(app._circle_waiting(7))
        app._arm_circle_wait(7)
        self.assertTrue(app._circle_waiting(7))
        self.assertTrue(app._consume_circle_wait(7))
        self.assertFalse(app._consume_circle_wait(7))  # one-shot

    def test_expired_wait_is_not_active(self):
        self.store_data["circle_wait:7"] = time.time() - app.CIRCLE_WAIT_SECONDS - 1
        self.assertFalse(app._circle_waiting(7))

    def test_clear_disarms(self):
        app._arm_circle_wait(7)
        app._clear_circle_wait(7)
        self.assertIn("circle_wait:7", self.deleted)
        self.assertFalse(app._circle_waiting(7))

    def test_garbage_value_not_waiting(self):
        self.store_data["circle_wait:7"] = "not-a-timestamp"
        self.assertFalse(app._circle_waiting(7))


def _mp4_bytes():
    def box(typ, payload):
        return struct.pack(">I", 8 + len(payload)) + typ + payload
    mvhd = b"\x00" * 4 + struct.pack(">IIII", 0, 0, 1000, 65000) + b"\x00" * 80
    tkhd = b"\x00\x00\x00\x07" + b"\x00" * 32 + struct.pack(">II", 1280 << 16, 720 << 16)
    hdlr = b"\x00" * 8 + b"vide" + b"\x00" * 20
    stsz = b"\x00" * 8 + struct.pack(">I", 1234)
    mdia = box(b"hdlr", hdlr) + box(b"minf", box(b"stbl", box(b"stsz", stsz)))
    trak = box(b"tkhd", tkhd) + box(b"mdia", mdia)
    return (box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2")
            + box(b"moov", box(b"mvhd", mvhd) + box(b"trak", trak)))


class InfoQrCoinTests(unittest.TestCase):
    def test_media_info_card_from_header_probe(self):
        with patch.object(app, "t", lambda key, **kw: key):
            card = app.media_info_text(_mp4_bytes())
        self.assertIn("info_media", card)
        self.assertIn("video", card)
        self.assertIn("1280×720", card)
        self.assertIn("info_duration", card)
        self.assertIn("1234", card)

    def test_qr_png_magic(self):
        png = app._qr_png("https://example.com/hello")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 500)

    def test_coin_flip_keys(self):
        with patch.object(app, "t", lambda key, **kw: key):
            for _ in range(20):
                self.assertIn(app.coin_flip(), ("coin_heads", "coin_tails"))


class CardEffectTests(unittest.TestCase):
    """Effect buttons under the recognition card (user-sent audio)."""

    def test_effects_keyboard_callback_data(self):
        with patch.object(app, "t", lambda key, **kw: key):
            kb = app.effects_keyboard("UID123")
        datas = [b.callback_data for b in kb.inline_keyboard[0]]
        self.assertEqual(datas, ["fxs:UID123", "fxn:UID123", "fxb:UID123"])

    def test_run_card_effect_processes_original_file(self):
        import contextlib
        bot = Mock()
        with patch.object(app, "bot", bot), \
                patch.object(app, "t", lambda key, **kw: key), \
                patch.object(app, "cache_get", return_value="FILE_ID"), \
                patch.object(app, "_telegram_media_bytes", return_value=b"src"), \
                patch.object(app, "apply_effect", return_value=b"mp3") as apply_mock, \
                patch.object(app, "chat_action", lambda *a, **k: contextlib.nullcontext()):
            app.run_card_effect(123, 55, "slow", "UID1")
        apply_mock.assert_called_once_with(b"src", "slow")
        self.assertEqual(bot.send_audio.call_count, 1)
        self.assertEqual(bot.send_audio.call_args.kwargs["caption"], "fx_slow")
        self.assertEqual(bot.send_message.call_count, 0)

    def test_run_card_effect_missing_file_id(self):
        bot = Mock()
        with patch.object(app, "bot", bot), \
                patch.object(app, "t", lambda key, **kw: key), \
                patch.object(app, "cache_get", return_value=None), \
                patch.object(app, "apply_effect") as apply_mock:
            app.run_card_effect(123, 55, "bass", "UID1")
        apply_mock.assert_not_called()
        self.assertEqual(bot.send_audio.call_count, 0)
        bot.send_message.assert_called_once()


class TrackEffectButtonTests(unittest.TestCase):
    """Effect buttons on the ready audio the bot sends for a picked track:
    pressing one must re-process THAT delivered file (fxfile:t<media key>)."""

    TRACK = {"id": "yt_x", "url": "https://www.youtube.com/watch?v=abc",
             "title": "Song", "artist": "Artist", "duration": 200}

    @staticmethod
    def _datas(kb):
        return [b.callback_data for row in kb.inline_keyboard for b in row]

    def test_audio_keyboard_gains_effect_row(self):
        with patch.object(app, "t", lambda key, **kw: key):
            plain = app.audio_keyboard(self.TRACK)
            with_fx = app.audio_keyboard(self.TRACK, fx_cache_id="tabc")
        self.assertFalse(any(d and d.startswith("fx") for d in self._datas(plain)))
        self.assertEqual(self._datas(with_fx)[-3:], ["fxs:tabc", "fxn:tabc", "fxb:tabc"])

    def test_send_track_cached_file_gets_effect_buttons_and_cache(self):
        bot = Mock()
        cached = {}
        fx_key = "fxfile:t" + app.media_key(self.TRACK["url"])
        with patch.object(app, "bot", bot), \
                patch.object(app, "t", lambda key, **kw: key), \
                patch.object(app, "cache_get",
                             side_effect=lambda k, ttl=None: "CACHED_ID" if k.startswith("tgfile2:") else cached.get(k)), \
                patch.object(app, "cache_set",
                             side_effect=lambda k, v, ttl=None: cached.__setitem__(k, v)):
            self.assertEqual(app.send_track(5, dict(self.TRACK)), "ok")
        self.assertIn("fxs:t" + app.media_key(self.TRACK["url"]),
                      self._datas(bot.send_audio.call_args.kwargs["reply_markup"]))
        self.assertEqual(cached[fx_key], "CACHED_ID")

    def test_send_track_fresh_upload_edits_markup_with_effect_buttons(self):
        import contextlib
        bot = Mock()
        cached = {}
        fx_key = "fxfile:t" + app.media_key(self.TRACK["url"])
        msg = SimpleNamespace(message_id=77, audio=SimpleNamespace(file_id="FRESH_ID"))
        with patch.object(app, "bot", bot), \
                patch.object(app, "t", lambda key, **kw: key), \
                patch.object(app, "cache_get", side_effect=lambda k, ttl=None: cached.get(k)), \
                patch.object(app, "cache_set",
                             side_effect=lambda k, v, ttl=None: cached.__setitem__(k, v)), \
                patch.object(app, "loading_message", return_value=None), \
                patch.object(app, "chat_action", lambda *a, **k: contextlib.nullcontext()), \
                patch.object(app, "upload_track", return_value=msg) as upload_mock:
            self.assertEqual(app.send_track(5, dict(self.TRACK)), "ok")
        # The upload itself carries the plain keyboard (file_id unknown yet)…
        self.assertFalse(any(d and d.startswith("fx")
                             for d in self._datas(upload_mock.call_args.kwargs["reply_markup"])))
        # …then the sent message's keyboard is edited to add the effect buttons
        # for the file that was actually delivered.
        bot.edit_message_reply_markup.assert_called_once()
        edit = bot.edit_message_reply_markup.call_args
        self.assertEqual(edit.args, (5, 77))
        self.assertIn("fxs:t" + app.media_key(self.TRACK["url"]),
                      self._datas(edit.kwargs["reply_markup"]))
        self.assertEqual(cached[fx_key], "FRESH_ID")


if __name__ == "__main__":
    unittest.main()
