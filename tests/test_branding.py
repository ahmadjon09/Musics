"""Official-site branding: description site line + profile photo applied
once per bot (animated brand loop preferred, 192px logo fallback), for
the main bot and every auto-connected webhook bot alike."""

import io
import shutil
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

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


def _png_bytes(size=16):
    buf = io.BytesIO()
    Image.new("RGB", (size, size), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


def _gif_bytes():
    buf = io.BytesIO()
    img = Image.new("RGB", (32, 32), (200, 30, 30))
    img.save(buf, "GIF", save_all=True, append_images=[img.copy()],
             duration=100, loop=0)
    return buf.getvalue()


class FakeBotTarget:
    """Minimal TeleBot stand-in recording profile calls."""

    def __init__(self, bot_id=555, description="Hello music lover",
                 short="Music bot"):
        self.id = bot_id
        self.description = description
        self.short = short
        self.set_descriptions = []
        self.set_shorts = []
        self.photos = []

    def set_my_commands(self, commands, language_code=None):
        return True

    def get_my_description(self, language_code=None):
        return SimpleNamespace(description=self.description)

    def set_my_description(self, text, language_code=None):
        self.set_descriptions.append(text)
        return True

    def get_my_short_description(self, language_code=None):
        return SimpleNamespace(short_description=self.short)

    def set_my_short_description(self, text, language_code=None):
        self.set_shorts.append(text)
        return True

    def get_me(self):
        return SimpleNamespace(id=self.id, username="brandbot")

    def set_my_profile_photo(self, photo):
        self.photos.append(photo)
        return True


class BrandPhotoTests(unittest.TestCase):
    def setUp(self):
        self.store = _FakeMetaStore()
        self.target = FakeBotTarget()

    def _assets(self, gif=b"GIF89a-fake", png=None):
        png = _png_bytes() if png is None else png
        return {app.BRAND_GIF_URL: gif, app.BRAND_LOGO_URL: png}

    def test_animated_loop_preferred_then_applied_once(self):
        assets = self._assets()
        with patch.object(app, "store", self.store), \
                patch.object(app, "_fetch_brand_asset",
                             side_effect=lambda url, name, magic: assets[url]), \
                patch.object(app, "_gif_to_mp4", return_value=b"fake-mp4"):
            app._apply_bot_photo(self.target, 555)
            self.assertEqual(len(self.target.photos), 1)
            self.assertIsInstance(self.target.photos[0],
                                  app.types.InputProfilePhotoAnimated)
            self.assertEqual(self.store.meta["branding_photo"], {"555": "animated"})
            # second call: already branded — nothing re-uploaded/re-fetched
            app._apply_bot_photo(self.target, 555)
            self.assertEqual(len(self.target.photos), 1)

    def test_static_logo_fallback_when_animation_unavailable(self):
        assets = self._assets()
        with patch.object(app, "store", self.store), \
                patch.object(app, "_fetch_brand_asset",
                             side_effect=lambda url, name, magic: assets[url]), \
                patch.object(app, "_gif_to_mp4", return_value=None):
            app._apply_bot_photo(self.target, 555)
        self.assertEqual(len(self.target.photos), 1)
        self.assertIsInstance(self.target.photos[0],
                              app.types.InputProfilePhotoStatic)
        self.assertEqual(self.store.meta["branding_photo"], {"555": "static"})

    def test_nothing_applied_when_assets_missing(self):
        with patch.object(app, "store", self.store), \
                patch.object(app, "_fetch_brand_asset", return_value=None):
            app._apply_bot_photo(self.target, 555)
        self.assertEqual(self.target.photos, [])
        self.assertNotIn("branding_photo", self.store.meta)


class BrandDescriptionTests(unittest.TestCase):
    def _setup(self, target):
        with patch.object(app, "_apply_bot_photo"):
            app.setup_bot_profile(target)

    def test_site_appended_when_missing(self):
        target = FakeBotTarget(description="Hello music lover", short="Music bot")
        self._setup(target)
        self.assertTrue(target.set_descriptions)
        self.assertIn("kuyim.uz", target.set_descriptions[0])
        self.assertTrue(target.set_shorts)
        self.assertIn("kuyim.uz", target.set_shorts[0])

    def test_site_not_duplicated_when_present(self):
        target = FakeBotTarget(description="Site: https://kuyim.uz — welcome!",
                               short="🌐 kuyim.uz music bot")
        self._setup(target)
        self.assertEqual(target.set_descriptions, [])
        self.assertEqual(target.set_shorts, [])

    def test_empty_description_gets_full_default_with_site(self):
        target = FakeBotTarget(description="", short="")
        self._setup(target)
        self.assertIn("kuyim.uz", target.set_descriptions[0])


class BrandConversionTests(unittest.TestCase):
    def test_png_to_jpeg_magic(self):
        jpg = app._png_to_jpeg(_png_bytes())
        self.assertIsNotNone(jpg)
        self.assertTrue(jpg.startswith(b"\xff\xd8"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_gif_to_mp4_produces_mp4(self):
        mp4 = app._gif_to_mp4(_gif_bytes())
        self.assertIsNotNone(mp4)
        self.assertIn(b"ftyp", mp4[4:12])


class MountFrontTests(unittest.TestCase):
    """Regression for the production 405: a sub-app appended behind
    Gradio's frontend catch-all loses POSTs to it; front-mounting wins."""

    def test_front_mount_beats_catchall(self):
        from starlette.applications import Starlette
        from starlette.responses import JSONResponse, PlainTextResponse
        from starlette.routing import Mount, Route
        from starlette.testclient import TestClient

        async def catchall(request):
            return PlainTextResponse("frontend")

        async def ep(request):
            return JSONResponse({"ok": True})

        frontend = Starlette(routes=[Route("/{path:path}", catchall)])
        holder = Starlette(routes=[Mount("/", frontend)])
        sub = Starlette(routes=[Route("/{bot_id}", ep, methods=["POST"])])
        fake_demo = SimpleNamespace(app=holder)
        with patch.object(app, "demo", fake_demo):
            app._mount_front("/tgw", sub, "tgw")
        client = TestClient(holder, raise_server_exceptions=False)
        self.assertEqual(client.post("/tgw/777", json={"update_id": 1}).status_code, 200)
        self.assertEqual(client.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
