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


class XFxtwitterPhotosTests(unittest.TestCase):
    def test_photos_in_order_full_size(self):
        payload = {"tweet": {"media": {"photos": [
            {"type": "photo", "url": "https://pbs.twimg.com/media/AAA.jpg", "width": 100, "height": 50},
            {"type": "photo", "url": "https://pbs.twimg.com/media/BBB.jpg?format=jpg&name=small",
             "width": 100, "height": 50},
            {"type": "photo", "formats": {"jpeg": "https://pbs.twimg.com/media/CCC.jpg?format=jpg"},
             "width": 100, "height": 50},
        ]}}}
        urls = x_media.x_photo_urls_fx("https://x.com/u/status/42", session=_session(payload))
        self.assertEqual(urls, [
            "https://pbs.twimg.com/media/AAA.jpg?name=orig",
            "https://pbs.twimg.com/media/BBB.jpg?format=jpg&name=small",
            "https://pbs.twimg.com/media/CCC.jpg?format=jpg&name=orig",
        ])

    def test_no_photos_is_empty_list(self):
        payload = {"tweet": {"media": {"video": {"variants": []}}}}
        self.assertEqual(
            x_media.x_photo_urls_fx("https://x.com/u/status/42", session=_session(payload)), [])


class XMediaEntriesTests(unittest.TestCase):
    """Mirror-API layers (2026-12): FxTwitter v2 first, legacy shape still
    accepted, VxTwitter when FxTwitter has nothing (syndication is 403)."""

    URL = "https://x.com/NASA/status/2102748685792596449"

    @staticmethod
    def _router_session(routes):
        session = Mock()

        def get(url, **kwargs):
            for key, payload in routes.items():
                if key in url:
                    return Mock(json=lambda p=payload: p, status_code=200)
            return Mock(json=lambda: {}, status_code=404)

        session.get.side_effect = get
        return session

    def test_v2_mixed_entries_in_order_variants_best_first(self):
        payload = {"code": 200, "status": {"media": {"all": [
            {"type": "photo", "url": "https://pbs.twimg.com/media/P1.jpg"},
            {"type": "video", "url": "https://video.twimg.com/v/1080.mp4", "formats": [
                {"url": "https://video.twimg.com/v/pl.m3u8", "container": "m3u8"},
                {"url": "https://video.twimg.com/v/480.mp4", "bitrate": 288000, "container": "mp4"},
                {"url": "https://video.twimg.com/v/1080.mp4", "bitrate": 10368000, "container": "mp4"},
            ]},
            {"type": "gif", "url": "https://video.twimg.com/g/240.mp4", "formats": [
                {"url": "https://video.twimg.com/g/240.mp4", "bitrate": 0, "container": "mp4"}]},
        ]}}}
        session = self._router_session({"api.fxtwitter.com/2/status/": payload})
        entries = x_media.x_media_entries(self.URL, session=session)
        self.assertEqual([e["kind"] for e in entries], ["photo", "video", "gif"])
        self.assertEqual(entries[0]["url"], "https://pbs.twimg.com/media/P1.jpg?name=orig")
        self.assertEqual([v["url"] for v in entries[1]["variants"]],
                         ["https://video.twimg.com/v/1080.mp4",
                          "https://video.twimg.com/v/480.mp4"])
        variants = x_media.x_media_variants(self.URL, session=session)
        self.assertEqual(variants[0]["url"], "https://video.twimg.com/v/1080.mp4")
        self.assertTrue(variants[-1]["gif"])

    def test_vxtwitter_fallback_when_fxtwitter_empty(self):
        # Real VxTwitter payloads call photos "image", not "photo" — and can
        # mix a video and an image in ONE post (tweet 1577730467436138524).
        vx = {"media_extended": [
            {"type": "video", "url": "https://video.twimg.com/tweet_video/FeU5fh1XkA0vDAE.mp4"},
            {"type": "image", "url": "https://pbs.twimg.com/media/FeU5fhPXkCoZXZB.jpg"},
        ], "mediaURLs": []}
        session = self._router_session({"api.vxtwitter.com/status/": vx})
        entries = x_media.x_media_entries(self.URL, session=session)
        self.assertEqual([e["kind"] for e in entries], ["video", "photo"])
        self.assertEqual(entries[0]["url"], "https://video.twimg.com/tweet_video/FeU5fh1XkA0vDAE.mp4")
        self.assertEqual(entries[1]["url"], "https://pbs.twimg.com/media/FeU5fhPXkCoZXZB.jpg?name=orig")


class CobaltLocalProcessingTests(unittest.TestCase):
    def _fake_run(self, payload):
        def fake_run(cmd, **kwargs):
            with open(cmd[-1], "wb") as f:
                f.write(payload)
            return Mock(returncode=0)
        return fake_run

    def test_merge_two_tunnels(self):
        fetched = []
        def fake_fetch(url):
            fetched.append(url)
            return (b"stream", "video/mp4")
        with patch.object(app, "fetch_limited", fake_fetch), \
                patch.object(app.subprocess, "run", self._fake_run(b"merged")):
            result = app._media_cobalt_local({
                "type": "merge", "tunnel": ["http://v", "http://a"],
                "output": {"filename": "clip.mp4"}})
        self.assertEqual(fetched, ["http://v", "http://a"])
        item = result["items"][0]
        self.assertEqual((item["kind"], item["data"], item["name"]), ("video", b"merged", "clip.mp4"))

    def test_remux_single_tunnel(self):
        with patch.object(app, "fetch_limited", return_value=(b"webm", "video/webm")), \
                patch.object(app.subprocess, "run", self._fake_run(b"mp4bytes")):
            result = app._media_cobalt_local({
                "type": "remux", "tunnel": ["http://v"],
                "output": {"filename": "clip.mp4"}})
        item = result["items"][0]
        self.assertEqual((item["kind"], item["data"]), ("video", b"mp4bytes"))

    def test_no_tunnels_raises(self):
        with self.assertRaises(RuntimeError):
            app._media_cobalt_local({"type": "merge", "tunnel": []})


class CobaltRequestRetryTests(unittest.TestCase):
    def _resp(self, code, payload):
        return Mock(status_code=code, json=lambda: payload)

    def test_5xx_retried_once(self):
        ok = self._resp(200, {"status": "tunnel", "url": "http://x", "filename": "a.mp4"})
        bad = self._resp(500, {"status": "error", "error": {"code": "error.unknown"}})
        with patch.object(app.web, "post", side_effect=[bad, ok]) as post:
            self.assertEqual(app.cobalt_request("https://example.com/v")["status"], "tunnel")
        self.assertEqual(post.call_count, 2)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["localProcessing"], "disabled")
        self.assertFalse(body["allowH265"])

    def test_youtube_audio_requests_better_audio(self):
        with patch.object(app, "cobalt_request",
                          return_value={"status": "tunnel", "url": "http://x"}) as req, \
                patch.object(app, "fetch_limited", return_value=(b"mp3", "audio/mpeg")):
            self.assertEqual(app._audio_cobalt("https://www.youtube.com/watch?v=abc"), b"mp3")
        kwargs = req.call_args.kwargs
        self.assertTrue(kwargs.get("youtubeBetterAudio"))
        self.assertTrue(kwargs.get("alwaysProxy"))


class EngineRuntimeTests(unittest.TestCase):
    """JS-runtime selection and login-wall error mapping (platform outages
    traced to a missing node binary are invisible without these)."""

    def test_js_runtimes_only_existing_binaries(self):
        runtimes = app._js_runtimes()
        self.assertIsInstance(runtimes, dict)
        self.assertTrue(set(runtimes) <= {"deno", "node"})
        for cfg in runtimes.values():
            self.assertIn("path", cfg)

    def test_facebook_parse_error_maps_to_login(self):
        err = app._ytdlp_error(Exception("[facebook] 12345: Cannot parse data"))
        self.assertEqual(err.key, "err_login")

    def test_instagram_json_error_maps_to_login(self):
        err = app._ytdlp_error(Exception("[Instagram] Failed to parse JSON: Expecting value"))
        self.assertEqual(err.key, "err_login")


if __name__ == "__main__":
    unittest.main()
