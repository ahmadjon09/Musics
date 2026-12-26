import pytest
from starlette.testclient import TestClient

from providers import config, http_api, media_post, playlist as playlist_mod
from providers.http_api import make_app
from providers.media_post import (
    MAX_MEDIA_BYTES,
    classify_entry,
    parse_fxtwitter,
    pick_video_format,
)
from providers.roundify import (
    RoundifyError,
    build_args,
    parse_probe,
    round_target,
)

MB = 1024 * 1024


def _entry(formats=None, **kw):
    entry = {"id": "x", "title": "Post", "duration": 30}
    if formats is not None:
        entry["formats"] = formats
    entry.update(kw)
    return entry


def _classify(entry):
    out = []
    classify_entry(entry, out)
    return out


# ------------------------------------------------------------ classification

def test_video_format_prefers_largest_within_budget():
    formats = [
        {"url": "https://v/low.mp4", "ext": "mp4", "vcodec": "avc1", "acodec": "aac",
         "height": 360, "width": 640, "filesize": 5 * MB},
        {"url": "https://v/high.mp4", "ext": "mp4", "vcodec": "avc1", "acodec": "aac",
         "height": 720, "width": 1280, "filesize": 20 * MB},
        {"url": "https://v/huge.mp4", "ext": "mp4", "vcodec": "avc1", "acodec": "aac",
         "height": 2160, "width": 3840, "filesize": 200 * MB},
    ]
    assert pick_video_format(formats)["url"] == "https://v/high.mp4"
    items = _classify(_entry(formats))
    assert items[0]["kind"] == "video"
    assert not items[0].get("needs_transcode")


def test_oversized_video_marked_for_transcode():
    formats = [{"url": "https://v/big.mp4", "ext": "mp4", "vcodec": "avc1",
                "acodec": "aac", "height": 1080, "filesize": 90 * MB}]
    items = _classify(_entry(formats))
    assert items[0]["needs_transcode"] is True


def test_gif_format_is_animation_not_photo():
    formats = [{"url": "https://v/a.gif", "ext": "gif", "vcodec": "gif",
                "acodec": "none", "filesize": 2 * MB}]
    items = _classify(_entry(formats))
    assert items[0]["kind"] == "animation"


def test_image_format_is_photo():
    formats = [{"url": "https://i/p.jpg", "ext": "jpg", "vcodec": "jpeg",
                "acodec": "none", "width": 1080, "height": 1350}]
    items = _classify(_entry(formats))
    assert items[0]["kind"] == "photo"
    assert items[0]["height"] == 1350


def test_carousel_mixed_entries_flattened():
    entry = {"entries": [
        _entry([{"url": "https://i/1.jpg", "ext": "jpg", "vcodec": "jpeg",
                 "acodec": "none", "width": 100, "height": 100}]),
        _entry([{"url": "https://v/2.gif", "ext": "gif", "vcodec": "gif",
                 "acodec": "none"}]),
        _entry([{"url": "https://v/3.mp4", "ext": "mp4", "vcodec": "avc1",
                 "acodec": "aac", "filesize": 3 * MB}]),
        _entry([{"url": "https://i/4.png", "ext": "png", "vcodec": "png",
                 "acodec": "none"}]),
    ]}
    kinds = [i["kind"] for i in _classify(entry)]
    assert kinds == ["photo", "animation", "video", "photo"]


def test_audio_only_entry():
    formats = [{"url": "https://a/s.m4a", "ext": "m4a", "vcodec": "none",
                "acodec": "aac", "abr": 128}]
    assert _classify(_entry(formats))[0]["kind"] == "audio"


def test_thumbnail_fallback_for_photo_only_post():
    entry = _entry([], thumbnails=[
        {"url": "https://i/small.jpg", "width": 100, "height": 100},
        {"url": "https://i/big.jpg", "width": 2048, "height": 1536},
    ])
    items = _classify(entry)
    assert items[0]["kind"] == "photo"
    assert items[0]["url"] == "https://i/big.jpg"


def test_storyboard_formats_ignored():
    formats = [{"url": "https://v/sb.jpg", "ext": "jpg", "vcodec": "mjpeg",
                "acodec": "none", "format_note": "storyboard"}]
    assert pick_video_format(formats) is None


# ---------------------------------------------------------------- FxTwitter

def test_parse_fxtwitter_mixed_media():
    data = {"tweet": {"media": {
        "photos": [{"url": "https://pbs.twimg.com/media/A.jpg", "width": 800, "height": 600}],
        "video": {"variants": [
            {"url": "https://video.twimg.com/v.mp4", "bitrate": 2176000,
             "content_type": "video/mp4"},
            {"url": "https://video.twimg.com/v.m3u8", "content_type": "application/x-mpegURL"},
        ]},
        "gif": {"variants": [
            {"url": "https://video.twimg.com/g.mp4", "content_type": "video/mp4"}]},
    }}}
    items = parse_fxtwitter(data)
    kinds = [i["kind"] for i in items]
    assert kinds == ["photo", "video", "animation"]


def test_is_x_url():
    assert media_post.is_x_url("https://x.com/user/status/123456")
    assert media_post.is_x_url("https://mobile.twitter.com/u/status/42?s=20")
    assert not media_post.is_x_url("https://x.com/user")
    assert not media_post.is_x_url("https://example.com/a/status/1")


# ------------------------------------------------------------------ roundify

def test_parse_probe():
    meta = parse_probe({
        "streams": [
            {"codec_type": "video", "width": 1920, "height": 1080, "duration": "12.5"},
            {"codec_type": "audio"},
        ],
        "format": {"duration": "12.5"},
    })
    assert meta["has_video"] and meta["has_audio"]
    assert meta["duration"] == 12.5


def test_round_target():
    assert round_target(1920, 1080) == 512
    assert round_target(480, 480) == 480
    assert round_target(481, 640) == 480  # odd -> even down
    with pytest.raises(RoundifyError):
        round_target(0, 100)


def test_build_args_long_video_trimmed_and_cropped():
    meta = {"width": 1080, "height": 1920, "duration": 120.0, "has_audio": True}
    args = build_args("in.mp4", "out.mp4", meta)
    joined = " ".join(args)
    assert "-t" in args and "60" in args
    assert "crop=1080:1080" in joined
    assert "scale=512:512" in joined
    assert "-an" not in args


def test_build_args_no_audio_and_bitrate():
    meta = {"width": 640, "height": 640, "duration": 10.0, "has_audio": False}
    args = build_args("in.mp4", "out.mp4", meta, bitrate=400000)
    assert "-an" in args
    assert "400000" in args
    assert "-t" not in args


# ------------------------------------------------------------------ playlist

def test_playlist_entry_youtube():
    track = playlist_mod.track_from_playlist_entry({
        "id": "abcdefghijk", "title": "Adele - Hello", "duration": 295,
        "channel": "Adele", "extractor": "youtube",
        "webpage_url": "https://www.youtube.com/watch?v=abcdefghijk",
    })
    assert track is not None
    assert track["source"] == "youtube"


def test_playlist_entry_soundcloud():
    track = playlist_mod.track_from_playlist_entry({
        "id": "12345", "title": "My Set Track", "duration": 200,
        "uploader": "DJ Example", "extractor": "soundcloud",
        "url": "https://soundcloud.com/dj/track1",
    })
    assert track is not None
    assert track["source"] == "soundcloud"
    assert track["title"] == "My Set Track"


def test_playlist_entry_garbage_skipped():
    assert playlist_mod.track_from_playlist_entry({"id": "x"}) is None
    assert playlist_mod.track_from_playlist_entry(None) is None


# ----------------------------------------------------------------- HTTP layer

class FakeMediaServices:
    def extract_media_manifest(self, url, max_items=10):
        assert url.startswith("https://")
        return {"title": "A post", "items": [{
            "kind": "animation", "ext": "mp4", "url": "https://cdn/x.mp4",
            "http_headers": {}, "width": 480, "height": 270, "duration": 5,
            "filesize": 1000, "name": "animation.mp4",
        }]}

    def media_bytes(self, token):
        assert token
        return b"gif-bytes", "mp4", "animation.mp4"

    def playlist(self, url, limit):
        return "My Playlist", [{
            "id": "yt_abcdefghijk", "source": "youtube", "title": "Song",
            "artist": "Artist", "duration": 200, "cover": None,
            "url": "https://www.youtube.com/watch?v=abcdefghijk"}]

    def roundify(self, data):
        if data == b"not-a-video":
            raise ValueError("this file has no video track")
        return b"round-mp4", {"duration": 12, "width": 512, "height": 512}

    def rehydrate(self, track):
        return track


@pytest.fixture()
def media_client(monkeypatch):
    monkeypatch.setattr(config, "KUYIM_API_TOKEN", "test-secret")
    return TestClient(make_app(FakeMediaServices()))


AUTH = {"Authorization": "Bearer test-secret"}


def test_extract_media_endpoint_and_signed_fetch(media_client):
    r = media_client.post("/v1/extract-media", json={"url": "https://x.com/a/status/1"},
                          headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "A post"
    item = body["items"][0]
    assert item["kind"] == "animation"
    assert item["stream_path"].startswith("/api/v1/media/")
    assert "url" not in item  # direct CDN url never leaks to clients

    r2 = media_client.get(item["stream_path"].removeprefix("/api"))  # signed, no bearer needed (bare app has no /api mount)
    assert r2.status_code == 200
    assert r2.content == b"gif-bytes"
    assert r2.headers["x-kuyim-ext"] == "mp4"


def test_playlist_endpoint(media_client):
    r = media_client.post("/v1/playlist", json={"url": "https://youtube.com/playlist?list=PLx"},
                          headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "My Playlist"
    assert body["tracks"][0]["sid"]


def test_roundify_endpoint(media_client):
    r = media_client.post("/v1/roundify", files={"file": ("v.mp4", b"vid", "video/mp4")},
                          headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.content == b"round-mp4"
    assert r.headers["x-kuyim-width"] == "512"

    r2 = media_client.post("/v1/roundify",
                           files={"file": ("v.mp4", b"not-a-video", "video/mp4")},
                           headers=AUTH)
    assert r2.status_code == 422
    assert r2.json()["error"] == "not_video"


def test_new_endpoints_require_auth(media_client):
    assert media_client.post("/v1/playlist", json={"url": "https://x"}).status_code == 401
    assert media_client.post("/v1/extract-media", json={"url": "https://x"}).status_code == 401
    assert media_client.post("/v1/roundify", files={"file": ("v", b"x")}).status_code == 401
