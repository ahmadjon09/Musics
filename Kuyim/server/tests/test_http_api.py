import time

import pytest
from starlette.testclient import TestClient

from providers import http_api
from providers.http_api import STORE, make_app

AUTH = {"Authorization": "Bearer test-secret"}


class FakeServices:
    def __init__(self):
        self.rehydrated = []

    def search(self, query, limit):
        return [
            {"id": "1", "source": "soundcloud", "title": "Song", "artist": "Artist",
             "duration": 200, "cover": None, "url": "https://soundcloud.com/a/b",
             "transcodings": [], "auth": "secret-auth"},
            {"id": "yt_abcdefghijk", "source": "youtube", "title": "Vid", "artist": "Artist",
             "duration": 180, "cover": None, "url": "https://www.youtube.com/watch?v=abcdefghijk",
             "music_score": 3},
        ][:limit]

    def recognize(self, data, limit=15):
        assert data == b"media-bytes"
        return {"recognized": {"title": "Song", "artist": "Artist"},
                "query": "Artist Song",
                "tracks": [{"id": "yt_abcdefghijk", "source": "youtube", "title": "Song",
                            "artist": "Artist", "duration": 200, "cover": None,
                            "url": "https://www.youtube.com/watch?v=abcdefghijk"}]}

    def prepare(self, track, max_bytes):
        assert track.get("id")
        return b"fake-mp3", "mp3", "Artist - Song.mp3"

    def extract_audio(self, url, max_bytes):
        assert url.startswith("https://")
        return b"extracted", "mp3"

    def lyrics(self, artist, title, query):
        return ("la la la", artist, title)

    def related(self, track, limit=20):
        return []

    def track_by_id(self, source, track_id):
        return {"id": track_id, "source": source, "title": "Found", "artist": "Artist",
                "duration": 200, "cover": None, "url": "https://www.youtube.com/watch?v=x"}

    def rehydrate(self, track):
        self.rehydrated.append(track)
        full = dict(track)
        full["transcodings"] = [{"url": "https://api-v2.soundcloud.com/x", "preset": "mp3_0_160",
                                 "protocol": "progressive", "mime": "audio/mpeg", "snipped": False}]
        return full


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(http_api.config, "KUYIM_API_TOKEN", "test-secret")
    return TestClient(make_app(FakeServices()))


def test_health_no_auth(client):
    r = client.get("/v1/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_search_requires_auth(client):
    assert client.post("/v1/search", json={"query": "x"}).status_code == 401


def test_search_registers_tracks_without_secrets(client):
    r = client.post("/v1/search", json={"query": "Artist Song"}, headers=AUTH)
    assert r.status_code == 200
    tracks = r.json()["tracks"]
    assert len(tracks) == 2 and all(t["sid"] for t in tracks)
    assert all("transcodings" not in t and "auth" not in t for t in tracks)


def test_stream_by_sid_and_signed_url(client):
    sid = STORE.register({"id": "yt_abcdefghijk", "source": "youtube", "title": "Vid",
                          "artist": "Artist", "duration": 180, "url": "https://www.youtube.com/watch?v=abcdefghijk"})
    r = client.post("/api-fy-nope", json={})  # route is /v1/stream on this app
    assert r.status_code == 404
    r = client.post("/v1/stream", json={"sid": sid}, headers=AUTH)
    assert r.status_code == 200 and r.content == b"fake-mp3"
    assert r.headers["x-kuyim-ext"] == "mp3"
    # Signed URL (Telegram inline fetch path): no bearer header.
    exp = int(time.time()) + 3600
    sig = http_api.sign_sid(sid, exp)
    r = client.get(f"/v1/s/{sid}?exp={exp}&sig={sig}")
    assert r.status_code == 200 and r.content == b"fake-mp3"
    r = client.get(f"/v1/s/{sid}?exp={exp}&sig=wrong")
    assert r.status_code == 401


def test_register_rehydrates_public_soundcloud_track(client):
    public = {"id": "42", "source": "soundcloud", "title": "Song", "artist": "Artist",
              "duration": 200, "cover": None, "url": "https://soundcloud.com/a/b"}
    r = client.post("/v1/tracks/register", json={"track": public}, headers=AUTH)
    assert r.status_code == 200 and r.json()["sid"]
    # The stored full track must have transcodings (rehydration happened).
    stored = STORE.get(r.json()["sid"])
    assert stored["transcodings"]


def test_recognize_multipart(client):
    r = client.post("/v1/recognize", headers=AUTH,
                    files={"file": ("clip.mp4", b"media-bytes", "video/mp4")})
    assert r.status_code == 200
    body = r.json()
    assert body["recognized"]["title"] == "Song" and body["tracks"][0]["sid"]


def test_lyrics_and_extract(client):
    r = client.post("/v1/lyrics", json={"artist": "Artist", "title": "Song"}, headers=AUTH)
    assert r.json()["found"] == ["la la la", "Artist", "Song"]
    r = client.post("/v1/extract-audio", json={"url": "https://example.com/v"}, headers=AUTH)
    assert r.status_code == 200 and r.content == b"extracted"


def test_api_disabled_without_token(monkeypatch):
    monkeypatch.setattr(http_api.config, "KUYIM_API_TOKEN", "")
    c = TestClient(make_app(FakeServices()))
    assert c.post("/v1/search", json={"query": "x"}).status_code == 503
    assert c.get("/v1/health").status_code == 200
