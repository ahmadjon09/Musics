"""Link-flow regression tests:
- direct media links are fetched before cobalt/yt-dlp (and only those),
- YouTube playlist URLs collapse to a single video,
- PO-token (bgutil) extractor args are env-gated,
- X GIFs come back from fxtwitter's media.gif as animation variants.
"""

import unittest
from unittest.mock import Mock, patch

import app
import x_media


class DirectMediaTests(unittest.TestCase):
    def test_direct_extensions_detected(self):
        for url in ("https://cdn.example.com/a/video.mp4",
                    "https://img.example.com/pic.JPG?size=large",
                    "https://example.com/x/clip.gif",
                    "https://example.com/stream.m3u8",
                    "https://example.com/song.mp3"):
            self.assertTrue(app._direct_media_ext(url), url)

    def test_platform_and_page_urls_are_not_direct(self):
        for url in ("https://www.youtube.com/watch?v=abc",
                    "https://x.com/u/status/123",
                    "https://www.instagram.com/reel/xyz/",
                    "https://example.com/article/123"):
            self.assertEqual(app._direct_media_ext(url), "", url)

    def test_direct_fetch_short_circuits(self):
        gif_bytes = b"GIF89a" + b"\x00" * 32
        with patch.object(app, "fetch_limited", return_value=(gif_bytes, "image/gif")):
            result = app._media_direct("https://cdn.example.com/clip.mp4")
        self.assertEqual(result["items"][0]["kind"], "animation")  # sniffed, not .mp4 label

    def test_direct_non_media_ext_falls_through(self):
        self.assertIsNone(app._media_direct("https://www.youtube.com/watch?v=abc"))

    def test_direct_fetch_failure_falls_through(self):
        with patch.object(app, "fetch_limited", side_effect=RuntimeError("boom")):
            self.assertIsNone(app._media_direct("https://cdn.example.com/video.mp4"))


class YoutubePlaylistNormalizeTests(unittest.TestCase):
    def test_watch_with_list_drops_playlist_params(self):
        url = app._strip_youtube_playlist_params(
            "https://www.youtube.com/watch?v=abc123&list=PLxyz&index=4")
        self.assertIn("v=abc123", url)
        self.assertNotIn("list=", url)
        self.assertNotIn("index=", url)

    def test_strip_is_noop_without_v(self):
        url = "https://www.youtube.com/playlist?list=PLxyz"
        self.assertEqual(app._strip_youtube_playlist_params(url), url)

    def test_normalize_watch_url(self):
        url = app._normalize_media_url("https://youtu.be/abc123?list=PLxyz")
        self.assertNotIn("list=", url)
        self.assertIn("abc123", url)

    def test_normalize_playlist_resolves_first_video(self):
        with patch.object(app, "_youtube_first_video_url",
                          return_value="https://www.youtube.com/watch?v=first1"):
            url = app._normalize_media_url("https://www.youtube.com/playlist?list=PLxyz")
        self.assertEqual(url, "https://www.youtube.com/watch?v=first1")

    def test_normalize_playlist_resolution_failure_keeps_url(self):
        original = "https://www.youtube.com/playlist?list=PLxyz"
        with patch.object(app, "_youtube_first_video_url", return_value=None):
            self.assertEqual(app._normalize_media_url(original), original)

    def test_normalize_leaves_other_urls_alone(self):
        url = "https://x.com/u/status/42?list=whatever"
        self.assertEqual(app._normalize_media_url(url), url)


class PotOptionsTests(unittest.TestCase):
    def test_inactive_without_env(self):
        with patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("YTDLP_POT_PROVIDER_URL", None)
            os.environ.pop("YTDLP_POT_SCRIPT_HOME", None)
            self.assertEqual(app._pot_extractor_args(), {})
            opts = {"quiet": True}
            self.assertIs(app._apply_pot_options("https://www.youtube.com/watch?v=x", opts), opts)

    def test_http_provider_enables_mweb_first_clients(self):
        with patch.dict("os.environ", {"YTDLP_POT_PROVIDER_URL": "http://127.0.0.1:4416"}):
            args = app._pot_extractor_args()
        self.assertEqual(args["youtube"]["player_client"], ["mweb", "tv", "web_safari"])
        self.assertEqual(args["youtubepot-bgutilhttp"]["base_url"], "http://127.0.0.1:4416")

    def test_pot_args_only_for_youtube(self):
        with patch.dict("os.environ", {"YTDLP_POT_PROVIDER_URL": "http://127.0.0.1:4416"}):
            opts = {"quiet": True}
            self.assertIs(app._apply_pot_options("https://soundcloud.com/a/b", opts), opts)


def _session(payload):
    resp = Mock()
    resp.json.return_value = payload
    session = Mock()
    session.get.return_value = resp
    return session


class XGifVariantTests(unittest.TestCase):
    def test_gif_and_video_variants_parsed(self):
        payload = {"tweet": {"media": {
            "gif": {"variants": [
                {"content_type": "video/mp4", "bitrate": 0,
                 "url": "https://video.twimg.com/tweet_video/abc.mp4"}]},
            "video": {"variants": [
                {"content_type": "video/mp4", "bitrate": 832000,
                 "url": "https://video.twimg.com/amplify_video/low.mp4"},
                {"content_type": "video/mp4", "bitrate": 2176000,
                 "url": "https://video.twimg.com/amplify_video/high.mp4"},
                {"content_type": "application/x-mpegURL",
                 "url": "https://video.twimg.com/amplify_video/playlist.m3u8"},
            ]},
        }}}
        variants = x_media.x_media_variants("https://x.com/u/status/42", session=_session(payload))
        by_url = {v["url"]: v for v in variants}
        self.assertEqual(len(variants), 3)  # m3u8 excluded
        self.assertTrue(by_url["https://video.twimg.com/tweet_video/abc.mp4"]["gif"])
        self.assertFalse(by_url["https://video.twimg.com/amplify_video/high.mp4"]["gif"])
        # best bitrate first
        self.assertEqual(variants[0]["bitrate"], 2176000)
        # compat wrapper still yields (url, bitrate) tuples
        pairs = x_media.x_video_urls("https://x.com/u/status/42", session=_session(payload))
        self.assertEqual(pairs[0][1], 2176000)

    def test_legacy_type_field_shape(self):
        payload = {"tweet": {"media": {"video": {"variants": [
            {"type": "video/mp4", "bitrate": 256000, "url": "https://v.twimg.com/a.mp4"}]}}}}
        variants = x_media.x_media_variants("https://x.com/u/status/42", session=_session(payload))
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0]["bitrate"], 256000)


if __name__ == "__main__":
    unittest.main()
