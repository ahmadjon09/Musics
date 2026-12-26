import pytest

from providers import search as search_mod
from providers.cache_mem import CACHE

SC_TRACK = {"id": "1", "source": "soundcloud", "title": "Song", "artist": "Artist",
            "duration": 200, "url": "https://soundcloud.com/a/b", "cover": None,
            "transcodings": [{"url": "https://e/x", "preset": "mp3_0_160",
                              "protocol": "progressive", "mime": "audio/mpeg", "snipped": False}],
            "has_original": True, "policy": ""}
YT_TRACK = {"id": "yt_abcdefghijk", "source": "youtube", "title": "Song (Official Video)",
            "artist": "Artist", "duration": 210, "url": "https://www.youtube.com/watch?v=abcdefghijk",
            "cover": None, "music_score": 5}


@pytest.fixture(autouse=True)
def clear_cache():
    CACHE._data.clear()  # white-box: tests share the process cache
    yield
    CACHE._data.clear()


def test_merge_interleave():
    merged = search_mod.merge_results(
        [{"id": "s1"}, {"id": "s2"}, {"id": "s3"}],
        [{"id": "y1"}, {"id": "y2"}], 10)
    assert [t["id"] for t in merged] == ["s1", "s2", "y1", "s3", "y2"]


def test_search_tracks_merges_and_ranks(monkeypatch):
    monkeypatch.setattr(search_mod.sc_mod, "search", lambda q, limit: [dict(SC_TRACK)])
    monkeypatch.setattr(search_mod.yt_mod, "search", lambda q, limit: [dict(YT_TRACK)])
    tracks = search_mod.search_tracks("Artist Song", limit=10)
    assert [t["source"] for t in tracks] == ["soundcloud", "youtube"]
    # Second call is served from the merged cache (providers not re-hit).
    monkeypatch.setattr(search_mod.sc_mod, "search",
                        lambda q, limit: (_ for _ in ()).throw(AssertionError("provider hit")))
    again = search_mod.search_tracks("Artist Song", limit=10)
    assert [t["id"] for t in again] == [t["id"] for t in tracks]
