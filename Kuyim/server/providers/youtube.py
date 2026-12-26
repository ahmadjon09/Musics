"""YouTube provider: parallel flat search + audio download via yt-dlp.

Search issues the music.youtube.com query and the plain ytsearch query
in PARALLEL (each on its own YoutubeDL — instances are not thread-safe)
and takes the first enough results per leg, closing lazy entry
generators so no continuation pages are fetched after the limit.
Downloads go through ytdlp_client's attempt chain (PO token provider,
player clients, cookies, proxy/WARP fallbacks).
"""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

import yt_dlp

from . import config
from .cache_mem import CACHE
from .textutil import strip_emojis
from .tracks import is_downloadable, normalize_track, youtube_track_from_entry
from . import ytdlp_client

log = logging.getLogger("kuyim.youtube")

_WATCH_RE = re.compile(r"(?:youtube\.com/(?:watch|shorts)|youtu\.be/)[\w\-]+", re.I)


def is_youtube_url(url):
    return ytdlp_client.is_youtube_url(url or "")


def _base_options():
    return {"quiet": True, "no_warnings": True, "skip_download": True,
            "socket_timeout": 8, "retries": 1, "extractor_retries": 1}


def search(query, limit=config.SEARCH_LIMIT):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    key = (f"ytsearch:{ytdlp_client.youtube_cookie_scope()}:"
           f"{ytdlp_client.youtube_egress_scope()}:{limit}:{query.lower()}")
    cached = CACHE.get(key, ttl=config.SEARCH_CACHE_TTL)
    if cached is not None:
        return [normalize_track(dict(t)) for t in cached if is_downloadable(t)][:limit]

    search_size = min(50, limit + 5)
    base_url = "https://www.youtube.com/"

    def run_query(search_url, attempt):
        opts = {**_base_options(), "extract_flat": "in_playlist", "playlistend": search_size,
                "retries": 0, "extractor_retries": 0}
        found = []
        with ytdlp_client.open_ydl(base_url, opts, attempt) as ydl:
            info = ydl.extract_info(search_url, download=False, process=False) or {}
            entries = info.get("entries") or ()
            try:
                for entry in entries:
                    track = youtube_track_from_entry(entry)
                    if track and is_downloadable(track):
                        found.append(normalize_track(track))
                        if len(found) >= limit:
                            break
            finally:
                close = getattr(entries, "close", None)
                if close:
                    close()
        return found

    def run_both(attempt):
        urls = []
        if config.YOUTUBE_MUSIC_SEARCH:
            urls.append(f"https://music.youtube.com/search?q={quote_plus(query)}")
        urls.append(f"ytsearch{search_size}:{query}")
        if len(urls) == 1:
            return run_query(urls[0], attempt)
        with ThreadPoolExecutor(max_workers=len(urls), thread_name_prefix="ytq") as pool:
            futures = [pool.submit(run_query, u, attempt) for u in urls]
            results = []
            for future in futures:
                try:
                    results.append(future.result())
                except Exception as e:
                    log.info("YouTube search leg failed (%s)", type(e).__name__)
                    results.append([])
        tracks, seen = [], set()
        for found in results:
            for track in found:
                if track["id"] not in seen:
                    seen.add(track["id"])
                    tracks.append(track)
                    if len(tracks) >= limit:
                        break
            if len(tracks) >= limit:
                break
        tracks.sort(key=lambda tr: -tr.get("music_score", 0))
        return tracks

    tracks = ytdlp_client.run_with_attempts(base_url, run_both)
    # A leg that returned nothing because of a bot-check must not poison
    # the cache as a successful empty result.
    if tracks:
        CACHE.set(key, tracks, ttl=config.SEARCH_CACHE_TTL)
    return tracks


def track_from_url(url):
    """Full (non-flat) extraction of one watch URL -> track dict or None."""
    def run(attempt):
        with ytdlp_client.open_ydl(url, _base_options(), attempt) as ydl:
            return ydl.extract_info(url, download=False, process=False) or {}

    info = ytdlp_client.run_with_attempts(url, run)
    track = youtube_track_from_entry(
        {**info, "duration": info.get("duration")}) if info.get("duration") else None
    if track:
        return normalize_track(track)
    # Direct links are not subject to the search-only music filter.
    video_id = str(info.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return None
    from .textutil import split_artist_title
    raw = strip_emojis(info.get("track") or info.get("title") or "Unknown title")
    artist, title = split_artist_title(
        raw, (info.get("channel") or info.get("uploader") or "YouTube").removesuffix(" - Topic"))
    from .tracks import music_score
    return normalize_track({
        "id": "yt_" + video_id, "source": "youtube", "name": raw,
        "title": title, "artist": artist, "duration": int(info.get("duration") or 0),
        "cover": info.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "music_score": music_score(info, raw),
    })


def download_audio_to_file(url, out_dir, max_bytes):
    """Download bestaudio for a URL into out_dir; returns (path, info)."""
    import glob

    def run(attempt):
        opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": os.path.join(out_dir, "audio.%(ext)s"),
            "max_filesize": max_bytes,
            "socket_timeout": 30, "retries": 3, "fragment_retries": 10,
            "concurrent_fragment_downloads": 8,
            "http_chunk_size": 4 * 1024 * 1024,
            "hls_prefer_native": True,
            "match_filter": yt_dlp.utils.match_filter_func(
                f"!is_live & duration <=? {config.MAX_TRACK_SECONDS}"),
        }
        with ytdlp_client.open_ydl(url, opts, attempt) as ydl:
            return ydl.extract_info(url, download=True) or {}

    last_error = None
    for _ in range(2):  # one full retry for transient/truncated transfers
        try:
            info = ytdlp_client.run_with_attempts(url, run)
            break
        except Exception as e:
            reason = ytdlp_client.classify_error(e)
            if reason in ("drm", "region") or "larger than" in str(e):
                raise
            last_error = e
    else:
        raise last_error
    files = sorted(f for f in glob.glob(os.path.join(out_dir, "audio.*"))
                   if not f.endswith((".part", ".ytdl", ".json", ".temp")))
    if not files:
        raise RuntimeError("Download failed")
    return files[0], info
