"""Tests for the Mini App's auth, media helpers and status counters."""
import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import quote

import status as bot_status
from miniapp.auth import validate_init_data, current_user_id
from miniapp import build_miniapp_app, parse_admin_ids
import x_media
import instagram_music
import facebook_media
from starlette.testclient import TestClient


def _init_data(token, user, auth_date=None, query_id="AAE123"):
    pairs = {"auth_date": str(auth_date or int(time.time())), "query_id": query_id,
             "user": json.dumps(user)}
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    sig = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    parts = [f"{k}={quote(v, safe='')}" for k, v in pairs.items()]
    parts.append(f"hash={sig}")
    return "&".join(parts)


TOKEN = "123456:test-token"


class AuthTests(unittest.TestCase):
    def test_valid_init_data_parses_user(self):
        data = validate_init_data(_init_data(TOKEN, {"id": 7, "username": "u", "first_name": "N"}), TOKEN)
        self.assertIsNotNone(data)
        self.assertEqual(data["user"]["id"], 7)
        self.assertEqual(data["user"]["username"], "u")

    def test_tampered_hash_is_rejected(self):
        data = _init_data(TOKEN, {"id": 7})
        # change a field but keep the original hash -> signature must not match
        parts = [chunk for chunk in data.split("&") if not chunk.startswith("query_id=")]
        parts.append("query_id=BOGUS")
        tampered_str = "&".join(parts)
        self.assertIsNone(validate_init_data(tampered_str, TOKEN))

    def test_wrong_token_is_rejected(self):
        data = _init_data(TOKEN, {"id": 7})
        self.assertIsNone(validate_init_data(data, "wrong-token"))

    def test_missing_hash_is_rejected(self):
        self.assertIsNone(validate_init_data("user=%7B%22id%22%3A%207%7D", TOKEN))

    def test_hash_is_not_part_of_signed_string(self):
        # regression: including the hash inside the data-check-string must fail
        user = {"id": 7, "username": "x"}
        pairs = {"auth_date": str(int(time.time())), "user": json.dumps(user)}
        dcs_with_hash = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items())) + "\nhash=deadbeef"
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        sig = hmac.new(secret, dcs_with_hash.encode(), hashlib.sha256).hexdigest()
        good = _init_data(TOKEN, user)  # correct hash
        self.assertIsNotNone(validate_init_data(good, TOKEN))
        bad = "&".join(f"{k}={quote(v, safe='')}" for k, v in pairs.items()) + f"&hash={sig}"
        self.assertIsNone(validate_init_data(bad, TOKEN))

    def test_empty_token_is_rejected(self):
        data = _init_data(TOKEN, {"id": 7})
        self.assertIsNone(validate_init_data(data, ""))

    def test_current_user_id(self):
        data = _init_data(TOKEN, {"id": 42, "username": "y"})
        self.assertEqual(current_user_id(data, TOKEN), 42)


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


class MiniAppServerTests(unittest.TestCase):
    def setUp(self):
        self.token = "123456:test-token"
        self.svc = SimpleMiniAppServices()
        self.application = build_miniapp_app(self.svc)
        self.client = TestClient(self.application)

    def _headers(self, user_id=111, admin=False):
        data = _init_data(self.token, {"id": user_id, "username": "u", "first_name": "F"})
        return {"Authorization": "tma " + data}

    def test_health_and_index_are_public(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers.get("content-type", ""))

    def test_static_is_served_and_traversal_blocked(self):
        r = self.client.get("/static/styles.css")
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/static/..%2F..%2Fapp.py")
        self.assertIn(r.status_code, (400, 403, 404))

    def test_api_requires_auth(self):
        r = self.client.get("/api/bootstrap")
        self.assertEqual(r.status_code, 401)

    def test_bootstrap_ok_with_valid_init_data(self):
        r = self.client.get("/api/bootstrap", headers=self._headers(111))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["id"], 111)

    def test_admin_routes_require_admin(self):
        r = self.client.get("/api/admin/status", headers=self._headers(999))
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/api/admin/status", headers=self._headers(111))
        self.assertEqual(r.status_code, 200)

    def test_maintenance_toggle_and_cache_clear(self):
        self.svc.is_admin = lambda uid: True
        r = self.client.post("/api/admin/maintenance", json={"enabled": True}, headers=self._headers(111))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["maintenance"])
        r = self.client.post("/api/admin/maintenance", json={"enabled": False}, headers=self._headers(111))
        self.assertFalse(r.json()["maintenance"])
        r = self.client.post("/api/admin/cache/clear", json={"scope": "search"}, headers=self._headers(111))
        self.assertEqual(r.status_code, 200)

    def test_range_stream_supported(self):
        self.svc.is_admin = lambda uid: False
        self.svc.stream_track = lambda tid: {"data": b"0123456789", "ext": "mp3", "name": "song.mp3"}
        r = self.client.get("/api/tracks/t1/stream", headers=self._headers(111))
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/tracks/t1/stream",
                            headers={**self._headers(111), "Range": "bytes=2-5"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(r.content, b"2345")
        self.assertIn("bytes 2-5/10", r.headers.get("content-range", ""))

    def test_maintenance_service_blocks_and_unblocks(self):
        calls = []

        class Svc(SimpleMiniAppServices):
            def __init__(self):
                super().__init__()
                self._token = "123456:test-token"
            def is_admin(self, uid): return uid == 111
            def maintenance(self): return bool(self._maintenance)
            def set_maintenance(self, on):
                self._maintenance = bool(on)
                calls.append(bool(on))
                return bool(on)
        application = build_miniapp_app(Svc())
        client = TestClient(application)
        r = client.post("/api/admin/maintenance", json={"enabled": True}, headers=self._headers(111))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["maintenance"])
        r = client.post("/api/admin/maintenance", json={"enabled": False}, headers=self._headers(111))
        self.assertFalse(r.json()["maintenance"])
        self.assertEqual(calls, [True, False])


class SimpleMiniAppServices:
    """Minimal fake matching the duck type."""
    def __init__(self):
        self._token = TestSessionToken
        self.bot_username = "testbot"
        self._maintenance = False

    @property
    def bot_token(self):
        return self._token

    def is_admin(self, uid): return uid == 111
    def maintenance(self): return bool(self._maintenance)
    def set_maintenance(self, on):
        self._maintenance = bool(on)
        return bool(on)
    def search(self, q, limit=20): return []
    def get_track(self, tid): return None
    def history(self, limit=8): return []
    def stream_track(self, tid): return {"data": b"", "ext": "mp3", "name": "x.mp3"}
    def status_snapshot(self): return {"uptime_seconds": 1, "memory": {"used": 1, "percent": 1},
                                       "threads": 1, "cpu_percent": 1.0, "active_jobs": {"current": 0, "peak": 0},
                                       "requests_total": 0, "searches_total": 0, "tracks_downloaded": 0,
                                       "media_downloaded": 0, "errors_total": 0, "errors_last_hour": 0,
                                       "errors_per_minute": 0.0}
    def cache_stats(self): return {"entries": 0}
    def user_count(self): return 0
    def recent_logs(self, n=60): return []
    def broadcast(self, text): return {"sent": 0, "failed": 0}
    def cache_clear(self, scope): return {"deleted": 0}


class SimpleSessionToken(str):
    pass


# module-level token for SimpleMiniAppServices default
TestSessionToken = "123456:test-token"


if __name__ == "__main__":
    unittest.main()
