"""Tests for the Mini App's auth, media helpers and status counters."""
import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import quote

import status as bot_status
from app import parse_admin_ids
import x_media
import instagram_music
import facebook_media
from starlette.testclient import TestClient


class ParseAdminIdsTests(unittest.TestCase):
    def test_comma_and_space(self):
        self.assertEqual(parse_admin_ids("1, 2 3;4"), {1, 2, 3, 4})

    def test_non_numeric_ignored(self):
        self.assertEqual(parse_admin_ids("abc 12 -34 56.7"), {12})

    def test_empty(self):
        self.assertEqual(parse_admin_ids(""), set())
        self.assertEqual(parse_admin_ids(None), set())


class StatusCounterTests(unittest.TestCase):
    def setUp(self):
        self._snapshot = bot_status.get_status_snapshot()

    def test_counters_increment_and_snapshot(self):
        base_searches = bot_status.get_status_snapshot()["searches_total"]
        base_requests = bot_status.get_status_snapshot()["requests_total"]
        bot_status.add_search()
        bot_status.add_request()
        after = bot_status.get_status_snapshot()
        self.assertEqual(after["searches_total"], base_searches + 1)
        self.assertEqual(after["requests_total"], base_requests + 1)

    def test_active_jobs_inc_dec(self):
        before = bot_status.active_jobs()["current"]
        bot_status.active_job_inc()
        bot_status.active_job_inc()
        self.assertEqual(bot_status.active_jobs()["current"], before + 2)
        bot_status.active_job_dec()
        self.assertEqual(bot_status.active_jobs()["current"], before + 1)
        bot_status.active_job_dec()
        self.assertEqual(bot_status.active_jobs()["current"], before)

    def test_errors_tracked(self):
        before = bot_status.get_status_snapshot()["errors_total"]
        bot_status.add_error("TestError")
        after = bot_status.get_status_snapshot()
        self.assertEqual(after["errors_total"], before + 1)

    def test_snapshot_shape(self):
        snap = bot_status.get_status_snapshot()
        for key in ("uptime_seconds", "cpu_percent", "memory", "threads", "requests_total",
                    "searches_total", "tracks_downloaded", "media_downloaded", "errors_total"):
            self.assertIn(key, snap)


class XMediaTests(unittest.TestCase):
    def test_is_x_url(self):
        self.assertTrue(x_media.is_x_url("https://x.com/user/status/123456789"))
        self.assertTrue(x_media.is_x_url("https://twitter.com/user/status/123456789"))
        self.assertTrue(x_media.is_x_url("https://mobile.x.com/user/status/123456789"))
        self.assertFalse(x_media.is_x_url("https://example.com/user/status/123"))
        self.assertFalse(x_media.is_x_url("https://x.com/user/"))
        self.assertFalse(x_media.is_x_url("not a url"))

    def test_tweet_id(self):
        self.assertEqual(x_media.tweet_id("https://x.com/u/status/98765"), "98765")
        self.assertIsNone(x_media.tweet_id("https://example.com/"))

    def test_x_format_prefers_mp4(self):
        fmt = x_media.x_format()
        self.assertIn("mp4", fmt)
        self.assertIn("<=720", fmt)

    def test_status_page_images_filters_avatars(self):
        # construct a fake session returning an HTML blob with two image URLs
        class FakeResp:
            text = ('<meta property="og:image" content="https://pbs.twimg.com/media/FAKE1.jpg">'
                    '<img src="https://pbs.twimg.com/profile_images/xyz.jpg">'
                    '<img src="https://pbs.twimg.com/media/FAKE2.jpg">')
        class FakeSession:
            def get(self, url, **kwargs): return FakeResp()
        imgs = x_media.status_page_images("https://x.com/u/status/1", session=FakeSession())
        self.assertIn("https://pbs.twimg.com/media/FAKE1.jpg", imgs)
        self.assertIn("https://pbs.twimg.com/media/FAKE2.jpg", imgs)
        self.assertFalse(any("profile_images" in i for i in imgs))


class InstagramMusicTests(unittest.TestCase):
    def test_shortcode_from_url(self):
        self.assertEqual(instagram_music.shortcode_from_url("https://www.instagram.com/p/AbC123/"), "AbC123")
        self.assertEqual(instagram_music.shortcode_from_url("https://www.instagram.com/reel/XyZ789/"), "XyZ789")
        self.assertIsNone(instagram_music.shortcode_from_url("https://example.com/p/AbC123/"))

    def test_parse_attributions_filters_and_dedupes(self):
        items = [
            {"song_name": "Song A", "artist_name": "Artist A", "uses_original_audio": True},
            {"song_name": "Song A", "artist_name": "Artist A", "uses_original_audio": True},
            {"song_name": "", "artist_name": "Artist B"},
            {"song_name": "Song B", "artist_name": "", "uses_original_audio": False},
        ]
        tracks = instagram_music.parse_attributions(items)
        titles = [t["title"] for t in tracks]
        self.assertEqual(titles, ["Song A", "Song B"])
        self.assertEqual(tracks[0]["uses_original_audio"], True)

    def test_parse_attributions_handles_non_dict(self):
        self.assertEqual(instagram_music.parse_attributions([None, "x", 42]), [])

    def test_extract_attributions_balanced_braces(self):
        page = 'clips_music_attribution_info={"song_name": "X", "artist_name": "Y", "nested": {"a": 1}}'
        out = instagram_music.extract_attributions(page)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["song_name"], "X")


class FacebookMediaTests(unittest.TestCase):
    def test_is_facebook_url(self):
        self.assertTrue(facebook_media.is_facebook_url("https://www.facebook.com/photo.php?fbid=123"))
        self.assertTrue(facebook_media.is_facebook_url("https://www.facebook.com/story.php?story_fbid=45"))
        self.assertFalse(facebook_media.is_facebook_url("https://example.com/"))

    def test_is_facebook_video(self):
        self.assertTrue(facebook_media.is_facebook_video("https://www.facebook.com/watch/?v=12345"))
        self.assertTrue(facebook_media.is_facebook_video("https://www.facebook.com/reel/789"))
        self.assertFalse(facebook_media.is_facebook_video("https://www.facebook.com/photo.php?fbid=1"))

    def test_is_facebook_post(self):
        self.assertTrue(facebook_media.is_facebook_post("https://www.facebook.com/story.php?story_fbid=98761"))
        self.assertTrue(facebook_media.is_facebook_post("https://www.facebook.com/posts/98761"))
        self.assertFalse(facebook_media.is_facebook_post("https://www.facebook.com/watch/?v=1"))

    def test_normalize_post_url(self):
        self.assertEqual(facebook_media.normalize_post_url("https://www.facebook.com/story.php?story_fbid=98761"),
                         "https://www.facebook.com/posts/98761")

    def test_download_facebook_photos_with_mock_gallery_dl(self):
        import facebook_media as fm
        real = fm._gallery_dl_json
        fm._gallery_dl_json = lambda *a, **k: [{"url": "https://cdn.example/1.jpg", "filename": "1.jpg"}]
        try:
            items = fm.download_facebook_photos("https://www.facebook.com/story.php?story_fbid=1")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["extension"], "jpg")
        finally:
            fm._gallery_dl_json = real

    def test_download_facebook_photos_empty_raises(self):
        import facebook_media as fm
        real = fm._gallery_dl_json
        fm._gallery_dl_json = lambda *a, **k: []
        try:
            with self.assertRaises(fm.GalleryDlError):
                fm.download_facebook_photos("https://www.facebook.com/posts/1")
        finally:
            fm._gallery_dl_json = real


if __name__ == "__main__":
    unittest.main()
