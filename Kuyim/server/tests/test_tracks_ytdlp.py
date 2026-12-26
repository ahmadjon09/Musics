import yt_dlp

from providers import ytdlp_client
from providers.audio_dl import parse_m3u8
from providers.tracks import (is_music_video, music_score, pick_transcoding,
                              public_track, youtube_track_from_entry)


def test_parse_m3u8():
    text = (
        "#EXTM3U\n"
        '#EXT-X-MAP:URI="init.mp4"\n'
        "#EXTINF:10,\n"
        "seg1.ts\n"
        "#EXTINF:10,\n"
        "https://cdn.example.com/seg2.ts\n"
    )
    init, segments = parse_m3u8(text, "https://example.com/path/list.m3u8")
    assert init == "https://example.com/path/init.mp4"
    assert segments == ["https://example.com/path/seg1.ts", "https://cdn.example.com/seg2.ts"]


def test_parse_m3u8_encrypted_rejected():
    try:
        parse_m3u8('#EXT-X-KEY:METHOD=AES-128,URI="k"\nseg.ts', "https://e.com/")
    except RuntimeError:
        pass
    else:
        raise AssertionError("encrypted playlist must be rejected")


def test_youtube_entry_mapping_and_filter():
    entry = {"id": "dQw4w9WgXcQ", "title": "Artist - Song (Official Video)",
             "duration": 212, "channel": "Artist - Topic", "thumbnail": "t.jpg",
             "track": "Artist - Song"}
    track = youtube_track_from_entry(entry)
    assert track["id"] == "yt_dQw4w9WgXcQ" and track["artist"] == "Artist" and track["title"] == "Song"
    assert track["music_score"] >= 3  # Topic + official hint
    assert public_track(track)["sid"] if "sid" in public_track(track) else True
    assert "transcodings" not in public_track(track)


def test_youtube_entry_non_music_filtered():
    assert youtube_track_from_entry(
        {"id": "dQw4w9WgXcQ", "title": "Guitar Tutorial Lesson 1", "duration": 600}) is None
    assert youtube_track_from_entry(
        {"id": "dQw4w9WgXcQ", "title": "Song", "duration": 20}) is None  # too short
    assert is_music_video("Some Song", 180) is True


def test_music_score_topic_and_shorts():
    assert music_score({"channel": "X - Topic"}, "Song") == 3
    assert music_score({"channel": "X", "original_url": "https://youtube.com/shorts/abc"}, "Song") == -2


def test_pick_transcoding_prefers_mp3_progressive():
    tcs = [
        {"url": "https://e/aac", "preset": "aac_160", "protocol": "hls", "mime": "audio/aac", "snipped": False},
        {"url": "https://e/mp3", "preset": "mp3_0_160", "protocol": "progressive", "mime": "audio/mpeg", "snipped": False},
        {"url": "https://e/preview/x", "preset": "mp3_0_160", "protocol": "progressive", "mime": "audio/mpeg", "snipped": False},
    ]
    assert pick_transcoding(tcs)["url"].endswith("/mp3")


def test_ytdlp_options_accepted_by_ytdlp():
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    attempts = ytdlp_client._attempts(url)
    assert attempts and attempts[0].clients  # player-client chain present
    for attempt in attempts:
        opts = ytdlp_client.build_options(url, {"quiet": True, "no_warnings": True,
                                                "skip_download": True}, attempt)
        args = opts.get("extractor_args", {})
        assert args.get("youtube", {}).get("player_client") == attempt.clients
        assert args.get("youtubepot-bgutilhttp", {}).get("base_url")
        assert opts["js_runtimes"].keys() >= {"deno", "node"}
        # Real YoutubeDL must accept the options object (no ValueError).
        with yt_dlp.YoutubeDL(opts) as ydl:
            assert ydl.params["extractor_args"]["youtube"]["player_client"] == attempt.clients


def test_classify_errors():
    assert ytdlp_client.classify_error(Exception("Sign in to confirm you're not a bot")) == "botcheck"
    assert ytdlp_client.classify_error(Exception("HTTP Error 403: Forbidden")) in ("pot", "botcheck")
    assert ytdlp_client.classify_error(Exception("This video is unavailable")) == "unavailable"
    err = Exception("DRM protected")
    err.key = "err_drm"
    assert ytdlp_client.classify_error(err) == "drm"
