"""Source-specific media fallbacks: Pinterest, X/Twitter, Facebook, Instagram Stories."""
import ast
import json
import logging
import os
import re
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import facebook_media
import gallery_media
import pinterest_media
import telegram_media
import threads_media
import x_media
from instagram_media import is_instagram_post, is_instagram_story, story_media_url


class PinterestTests(unittest.TestCase):
    def test_is_pinterest_url(self):
        self.assertTrue(pinterest_media.is_pinterest_url("https://www.pinterest.com/pin/123/"))
        self.assertTrue(pinterest_media.is_pinterest_url("https://pin.it/abc"))
        self.assertTrue(pinterest_media.is_pinterest_url("https://br.pinterest.com/pin/1/"))
        self.assertTrue(pinterest_media.is_pinterest_url("https://pinterest.co.uk/pin/1/"))
        self.assertFalse(pinterest_media.is_pinterest_url("https://example.com/pin/1"))
        self.assertFalse(pinterest_media.is_pinterest_url("pinterest.com"))
        self.assertFalse(pinterest_media.is_pinterest_url("https://pinterest.com.evil.test/"))

    def _session(self, html, status=200):
        resp = Mock(status_code=status, text=html, url="https://www.pinterest.com/pin/1/")
        session = Mock()
        session.get.return_value = resp
        return session

    def test_video_pin_json_is_parsed_and_best_height_wins(self):
        data = {"props": {"video_list": {
            "V_480p": {"url": "https://v1.pinimg.com/videos/720p/old.mp4"},
            "V_720p": {"url": "https://v1.pinimg.com/videos/720p/main.mp4"},
        }}}
        html = '<html><script id="__PWS_DATA__" type="application/json">%s</script></html>' % json.dumps(data)
        session = self._session(html)
        url = pinterest_media.pinterest_media_url("https://www.pinterest.com/pin/1/", session=session)
        self.assertEqual(url, "https://v1.pinimg.com/videos/720p/main.mp4")

    def test_plain_html_scan_finds_mp4_when_json_is_absent(self):
        html = '<video src="https://v1.pinimg.com/x/fallback.mp4"></video>'
        url = pinterest_media.pinterest_media_url("https://pin.it/x", session=self._session(html))
        self.assertEqual(url, "https://v1.pinimg.com/x/fallback.mp4")

    def test_m3u8_is_used_when_no_mp4_exists(self):
        html = 'manifest: "https://v1.pinimg.com/hls/abc/720p.m3u8"'
        url = pinterest_media.pinterest_media_url("https://pin.it/x", session=self._session(html))
        self.assertEqual(url, "https://v1.pinimg.com/hls/abc/720p.m3u8")

    def test_http_error_returns_none(self):
        self.assertIsNone(pinterest_media.pinterest_media_url(
            "https://www.pinterest.com/pin/1/", session=self._session("", status=404)))

    def test_network_error_returns_none(self):
        session = Mock()
        session.get.side_effect = OSError("boom")
        self.assertIsNone(pinterest_media.pinterest_media_url("https://pin.it/x", session=session))

    def test_best_prefers_mp4_over_manifest_and_caps_height(self):
        urls = ["https://v.pinimg.com/a.m3u8", "https://v.pinimg.com/2160p.mp4",
                "https://v.pinimg.com/720p.mp4"]
        self.assertEqual(pinterest_media._best(urls), "https://v.pinimg.com/720p.mp4")


class XMediaTests(unittest.TestCase):
    def test_x_format_sort_prefers_direct_http_and_bitrate(self):
        sort = x_media.x_format_sort()
        self.assertIn("res", sort)
        self.assertIn("vbr", sort)
        self.assertIn("proto:http", sort)
        self.assertIn("-proto:m3u8", sort)

    def test_is_x_url_accepts_x_and_twitter_hosts(self):
        self.assertTrue(x_media.is_x_url("https://x.com/u/status/123"))
        self.assertTrue(x_media.is_x_url("https://twitter.com/u/status/123"))
        self.assertTrue(x_media.is_x_url("https://www.twitter.com/u/status/123?s=21"))
        self.assertTrue(x_media.is_x_url("https://x.com/i/status/123"))
        self.assertFalse(x_media.is_x_url("https://x.com.u.test/u/status/123"))

    def _session(self, payload, ok=True):
        resp = Mock()
        resp.json.return_value = payload
        resp.raise_for_status = Mock()
        session = Mock()
        session.get.return_value = resp
        return session

    def test_x_video_urls_sorts_variants_by_bitrate(self):
        payload = {"tweet": {"media": {"video": {"variants": [
            {"type": "video/mp4", "bitrate": 832000, "url": "https://video.twimg.com/low.mp4"},
            {"type": "video/mp4", "bitrate": 2176000, "url": "https://video.twimg.com/high.mp4"},
            {"type": "application/x-mpegURL", "url": "https://video.twimg.com/manifest.m3u8"},
        ]}}}}
        urls = x_media.x_video_urls("https://x.com/u/status/42", session=self._session(payload))
        self.assertEqual([u for u, _ in urls],
                         ["https://video.twimg.com/high.mp4", "https://video.twimg.com/low.mp4"])

    def test_x_video_urls_failure_is_empty_not_raising(self):
        session = Mock()
        session.get.side_effect = OSError("down")
        self.assertEqual(x_media.x_video_urls("https://x.com/u/status/42", session=session), [])
        self.assertEqual(x_media.x_video_urls("https://example.com/nope", session=session), [])


class FacebookTests(unittest.TestCase):
    def test_video_and_post_detection(self):
        self.assertTrue(facebook_media.is_facebook_video("https://www.facebook.com/reel/123"))
        self.assertTrue(facebook_media.is_facebook_video("https://www.facebook.com/watch/?v=9"))
        self.assertTrue(facebook_media.is_facebook_post("https://www.facebook.com/story.php?story_fbid=1"))
        self.assertTrue(facebook_media.is_facebook_post("https://www.facebook.com/user/posts/5"))
        self.assertFalse(facebook_media.is_facebook_post("https://www.facebook.com/reel/123"))

    def test_story_php_is_converted_to_posts_form(self):
        self.assertEqual(
            facebook_media.normalize_post_url("https://www.facebook.com/story.php?story_fbid=99&id=1"),
            "https://www.facebook.com/posts/99")

    def _session(self, html, status=200):
        resp = Mock(status_code=status, text=html, url="https://facebook.com/x")
        session = Mock()
        session.get.return_value = resp
        return session

    def test_playable_url_is_extracted_and_unescaped(self):
        html = ('<script>{"playable_url_hd":"https:\\/\\/video.fbcdn.net\\/hd.mp4",'
                '"playable_url":"https:\\/\\/video.fbcdn.net\\/sd.mp4"}</script>')
        self.assertEqual(facebook_media.facebook_video_url("https://facebook.com/reel/1",
                                                           session=self._session(html)),
                         "https://video.fbcdn.net/hd.mp4")

    def test_mbasic_page_is_tried_when_original_has_no_video(self):
        session = Mock()

        def get(url, **kwargs):
            resp = Mock(status_code=200, url=url)
            resp.text = ("{}" if "mbasic" not in url else
                         '{"browser_native_sd_url":"https://video.fbcdn.net/x.mp4"}')
            return resp
        session.get.side_effect = get
        self.assertEqual(facebook_media.facebook_video_url("https://facebook.com/reel/1",
                                                           session=session),
                         "https://video.fbcdn.net/x.mp4")

    def test_no_video_returns_none(self):
        self.assertIsNone(facebook_media.facebook_video_url(
            "https://facebook.com/reel/1", session=self._session("<html>no video</html>")))


class InstagramStoryTests(unittest.TestCase):
    def test_story_url_detection(self):
        self.assertTrue(is_instagram_story("https://www.instagram.com/stories/username/123456/"))
        self.assertTrue(is_instagram_story("https://instagram.com/stories/highlights/99/"))
        self.assertFalse(is_instagram_story("https://www.instagram.com/p/abc/"))
        self.assertFalse(is_instagram_story("https://www.instagram.com/stories.example/"))
        self.assertFalse(is_instagram_post("https://www.instagram.com/stories/user/1/"))

    def _session(self, html, url="https://www.instagram.com/stories/user/1/"):
        resp = Mock(status_code=200, text=html, url=url)
        session = Mock()
        session.get.return_value = resp
        return session

    def test_public_story_video_url_from_page_json(self):
        html = '<script>{"story_video_url":"https://scontent.cdninstagram.com/v/story.mp4"}</script>'
        self.assertEqual(story_media_url("https://www.instagram.com/stories/user/1/",
                                         session=self._session(html)),
                         "https://scontent.cdninstagram.com/v/story.mp4")

    def test_login_redirect_returns_none(self):
        session = self._session("<html></html>", url="https://www.instagram.com/accounts/login/")
        self.assertIsNone(story_media_url("https://www.instagram.com/stories/user/1/", session=session))

    def test_network_error_returns_none(self):
        session = Mock()
        session.get.side_effect = OSError("down")
        self.assertIsNone(story_media_url("https://www.instagram.com/stories/user/1/", session=session))


_RUN_SOURCE_SOURCE = ast.parse(
    Path(__file__).resolve().parent.parent.joinpath("app.py").read_text())
_RUN_SOURCE_MODULE = ast.Module(
    body=[node for node in _RUN_SOURCE_SOURCE.body
          if (isinstance(node, (ast.FunctionDef, ast.ClassDef))
              and node.name in {"_run_source", "_SourceTimeout",
                                "_is_timeout_error", "_source_kind"})],
    type_ignores=[])


class RunSourceTimeoutTests(unittest.TestCase):
    """_run_source enforces SOURCE_TIMEOUTS and reports timeouts distinctly."""

    def _env(self, timeouts):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as PoolTimeoutError
        env = {
            "log": __import__("logging").getLogger("test"),
            "MEDIA_POOL": ThreadPoolExecutor(max_workers=2),
            "SOURCE_TIMEOUTS": timeouts,
            "PoolTimeoutError": PoolTimeoutError,
            "is_pinterest_url": pinterest_media.is_pinterest_url,
            "is_x_url": x_media.is_x_url,
            "is_facebook_url": facebook_media.is_facebook_url,
            "is_instagram_post": is_instagram_post,
            "is_instagram_story": is_instagram_story,
            "is_threads_url": threads_media.is_threads_url,
            "is_telegram_post_url": telegram_media.is_telegram_post_url,
            "gallery_kind": gallery_media.gallery_kind,
        }
        exec(compile(_RUN_SOURCE_MODULE, "app.py", "exec"), env)
        self.addCleanup(env["MEDIA_POOL"].shutdown, wait=False)
        return env

    def test_slow_fallback_raises_source_timeout(self):
        env = self._env({"default": 0.05})

        def slow(url, opts=None):
            import time
            time.sleep(2)

        with self.assertRaises(env["_SourceTimeout"]):
            env["_run_source"](slow, "https://example.com/video")

    def test_fast_fallback_returns_its_result(self):
        env = self._env({"default": 5})

        def quick(url, opts=None):
            return {"items": []}

        self.assertEqual(env["_run_source"](quick, "https://example.com/video"),
                         {"items": []})

    def test_fallback_errors_propagate_for_the_caller_to_isolate(self):
        env = self._env({"default": 5})

        def broken(url, opts=None):
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            env["_run_source"](broken, "https://example.com/video")

    def test_is_timeout_error(self):
        env = self._env({"default": 1})
        self.assertTrue(env["_is_timeout_error"]("urlopen error: Connection timed out"))
        self.assertTrue(env["_is_timeout_error"]("The read operation timed out"))
        self.assertFalse(env["_is_timeout_error"]("HTTP Error 404: Not Found"))


def _named(name):
    """A placeholder fallback with a stable __name__ for list assertions."""
    def fn(url, opts=None):
        return None
    fn.__name__ = name
    return fn


class SourceFallbackWiringTests(unittest.TestCase):
    """app.py routes each host to its own fallback list (AST-extracted)."""
    source = ast.parse(Path(__file__).resolve().parent.parent.joinpath("app.py").read_text())
    module = ast.Module(body=[node for node in source.body
                              if isinstance(node, ast.FunctionDef)
                              and node.name in {"_media_fallbacks", "_source_kind"}],
                        type_ignores=[])

    env = {
        "is_pinterest_url": pinterest_media.is_pinterest_url,
        "is_x_url": x_media.is_x_url,
        "is_facebook_url": facebook_media.is_facebook_url,
        "is_facebook_post": facebook_media.is_facebook_post,
        "is_facebook_video": facebook_media.is_facebook_video,
        "is_instagram_post": is_instagram_post,
        "is_instagram_story": is_instagram_story,
        "is_threads_url": threads_media.is_threads_url,
        "is_telegram_post_url": telegram_media.is_telegram_post_url,
        "gallery_kind": gallery_media.gallery_kind,
        # fallback wrappers are resolved only when a list is built for that host
        "_pinterest_video_fallback": _named("_pinterest_video_fallback"),
        "_pinterest_photo": _named("_pinterest_photo"),
        "_x_video_fallback": _named("_x_video_fallback"),
        "_x_photo_fallback": _named("_x_photo_fallback"),
        "_x_media_fallback": _named("_x_media_fallback"),
        "_x_gallery_fallback": _named("_x_gallery_fallback"),
        "_facebook_photo_fallback": _named("_facebook_photo_fallback"),
        "_facebook_video_fallback": _named("_facebook_video_fallback"),
        "_instagram_story_fallback": _named("_instagram_story_fallback"),
        "_threads_fallback": _named("_threads_fallback"),
        "_telegram_fallback": _named("_telegram_fallback"),
        "_gallery_fallback": _named("_gallery_fallback"),
    }
    exec(compile(module, "app.py", "exec"), env)

    @staticmethod
    def _names(url):
        return [fn.__name__ for fn in SourceFallbackWiringTests.env["_media_fallbacks"](url)]

    def test_pinterest_gets_video_then_photo(self):
        self.assertEqual(self._names("https://pin.it/abc"),
                         ["_pinterest_video_fallback", "_pinterest_photo"])

    def test_x_gets_unified_media_then_gallery(self):
        self.assertEqual(self._names("https://x.com/u/status/1"),
                         ["_x_media_fallback", "_x_gallery_fallback"])

    def test_facebook_post_and_reel_routes(self):
        self.assertEqual(self._names("https://facebook.com/user/posts/1"),
                         ["_facebook_photo_fallback", "_facebook_video_fallback"])
        self.assertEqual(self._names("https://facebook.com/reel/1"),
                         ["_facebook_video_fallback"])

    def test_story_route_and_unknown_host(self):
        self.assertEqual(self._names("https://instagram.com/stories/u/1/"),
                         ["_instagram_story_fallback"])
        self.assertEqual(self._names("https://example.com/video"), [])

    def test_threads_telegram_gallery_routes(self):
        self.assertEqual(self._names("https://www.threads.net/@user/post/abc"),
                         ["_threads_fallback"])
        self.assertEqual(self._names("https://t.me/durov/123"),
                         ["_telegram_fallback"])
        self.assertEqual(self._names("https://bsky.app/profile/a.bsky.social/post/3lxyz"),
                         ["_gallery_fallback"])
        self.assertEqual(self._names("https://www.reddit.com/r/pics/comments/abc/title/"),
                         ["_gallery_fallback"])
        self.assertEqual(self._names("https://mastodon.social/@user/112233"),
                         ["_gallery_fallback"])

    def test_source_kind(self):
        self.assertEqual(self.env["_source_kind"]("https://pin.it/x"), "pinterest")
        self.assertEqual(self.env["_source_kind"]("https://x.com/u/status/1"), "x")
        self.assertEqual(self.env["_source_kind"]("https://facebook.com/reel/1"), "facebook")
        self.assertEqual(self.env["_source_kind"]("https://instagram.com/stories/u/1/"), "instagram")
        self.assertEqual(self.env["_source_kind"]("https://tiktok.com/@a/video/1"), "default")


class ParallelItemDownloadTests(unittest.TestCase):
    """Photos AND videos of one post download concurrently via ITEM_POOL.

    A Barrier(n, timeout) inside the fetch mock proves concurrency: the
    serial loop could never release it and the test would fail.
    """

    source = ast.parse(Path(__file__).resolve().parent.parent.joinpath("app.py").read_text())
    module = ast.Module(body=[node for node in source.body
                              if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                              and node.name in {"_fetch_items_parallel", "_x_photo_fallback",
                                                "_facebook_photo_fallback", "TooBigError",
                                                "MediaError", "media_item", "media_kind",
                                                "_ext", "strip_emojis"}],
                        type_ignores=[])

    def _env(self, **overrides):
        env = {
            "log": logging.getLogger("test"),
            "re": re, "os": os,
            "ITEM_POOL": ThreadPoolExecutor(max_workers=4),
            "MAX_CAROUSEL_ITEMS": 30,
            "VIDEO_EXT": {"mp4", "m4v", "mov", "webm", "mkv"},
            "PHOTO_EXT": {"jpg", "jpeg", "png", "webp"},
            "AUDIO_EXT": {"mp3", "m4a", "opus"},
            "fetch_limited": Mock(return_value=(b"blob", "image/jpeg")),
            "is_x_url": x_media.is_x_url,
            "x_photo_urls": Mock(return_value=[]), "x_photo_urls_fx": Mock(return_value=[]),
            "is_facebook_post": facebook_media.is_facebook_post,
            "GALLERY_DL_COOKIE_FILE": "",
            "YTDLP_COOKIE_FILE": "",
            "download_facebook_photos": Mock(return_value=[]),
            "GalleryDlError": facebook_media.GalleryDlError,
        }
        env.update(overrides)
        exec(compile(self.module, "app.py", "exec"), env)
        self.addCleanup(env["ITEM_POOL"].shutdown, wait=False)
        return env

    @staticmethod
    def _barrier_fetch(barrier):
        def fetch(url):
            barrier.wait()  # every ref must be in flight at the same time
            ctype = "video/mp4" if url.endswith(".mp4") else "image/jpeg"
            return url.encode(), ctype
        return fetch

    def test_facebook_photos_and_videos_download_concurrently(self):
        env = self._env(fetch_limited=self._barrier_fetch(threading.Barrier(3, timeout=5)))
        env["download_facebook_photos"] = Mock(return_value=[
            {"url": "https://f.test/1.jpg"},
            {"url": "https://f.test/2.mp4"},
            {"url": "https://f.test/3.jpg"},
        ])
        result = env["_facebook_photo_fallback"]("https://www.facebook.com/user/posts/1", None)
        self.assertIsNotNone(result)
        self.assertEqual([i["kind"] for i in result["items"]], ["photo", "video", "photo"])
        self.assertEqual([i["data"] for i in result["items"]],
                         [b"https://f.test/1.jpg", b"https://f.test/2.mp4", b"https://f.test/3.jpg"])

    def test_x_photos_download_concurrently_and_keep_order(self):
        env = self._env(fetch_limited=self._barrier_fetch(threading.Barrier(3, timeout=5)))
        env["x_photo_urls"] = Mock(return_value=["https://x.test/a.jpg",
                                                 "https://x.test/b.jpg",
                                                 "https://x.test/c.jpg"])
        result = env["_x_photo_fallback"]("https://x.com/u/status/1", None)
        self.assertIsNotNone(result)
        self.assertEqual([i["kind"] for i in result["items"]], ["photo", "photo", "photo"])
        self.assertEqual([i["data"] for i in result["items"]],
                         [b"https://x.test/a.jpg", b"https://x.test/b.jpg", b"https://x.test/c.jpg"])

    def test_broken_item_is_skipped_without_losing_the_rest(self):
        def fetch(url):
            if "bad" in url:
                raise ValueError("broken")
            return url.encode(), "image/jpeg"
        env = self._env(fetch_limited=fetch)
        env["x_photo_urls"] = Mock(return_value=["https://x.test/ok1.jpg",
                                                 "https://x.test/bad.jpg",
                                                 "https://x.test/ok2.jpg"])
        result = env["_x_photo_fallback"]("https://x.com/u/status/1", None)
        self.assertEqual([i["data"] for i in result["items"]],
                         [b"https://x.test/ok1.jpg", b"https://x.test/ok2.jpg"])

    def test_too_big_aborts_the_whole_download(self):
        env = self._env()

        def fetch(url):
            if "big" in url:
                raise env["TooBigError"]()
            return url.encode(), "image/jpeg"

        env["fetch_limited"] = fetch
        env["download_facebook_photos"] = Mock(return_value=[
            {"url": "https://f.test/ok.jpg"},
            {"url": "https://f.test/big.mp4"},
        ])
        with self.assertRaises(env["TooBigError"]):
            env["_facebook_photo_fallback"]("https://www.facebook.com/user/posts/1", None)

    def test_empty_refs_return_none_without_touching_the_pool(self):
        env = self._env()
        env["x_photo_urls"] = Mock(return_value=[])
        self.assertIsNone(env["_x_photo_fallback"]("https://x.com/u/status/1", None))


if __name__ == "__main__":
    unittest.main()
