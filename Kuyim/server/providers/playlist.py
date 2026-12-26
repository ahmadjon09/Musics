"""Playlist expansion for the bot's /playlist command.

User sends a YouTube playlist (or SoundCloud set) link with /playlist;
we expand it to full tracks through the same yt-dlp attempt chain the
search uses, then the HTTP layer registers them like search results so
the bot's normal results keyboard can play/download each one.
"""

import logging

from . import ytdlp_client
from .tracks import normalize_track, youtube_track_from_entry

log = logging.getLogger(__name__)


def track_from_playlist_entry(entry):
    """One flat playlist entry -> full track dict, or None to skip it."""
    if not isinstance(entry, dict):
        return None
    extractor = str(entry.get("extractor_key") or entry.get("extractor") or "").lower()
    page_url = str(entry.get("webpage_url") or entry.get("url") or "")
    if extractor == "youtube" or "youtube.com" in page_url or "youtu.be" in page_url:
        return youtube_track_from_entry(entry)
    if extractor == "soundcloud" or "soundcloud.com" in page_url:
        track_id = str(entry.get("id") or "")
        title = str(entry.get("title") or "").strip()
        if not track_id or not title or not page_url.startswith("http"):
            return None
        return normalize_track({
            "source": "soundcloud",
            "id": track_id,
            "soundcloud_id": track_id,
            "title": title,
            "artist": str(entry.get("artist") or entry.get("uploader") or "SoundCloud"),
            "duration": int(entry.get("duration") or 0),
            "url": page_url,
            "cover": None,
        })
    return None


def expand_playlist(url, limit=30):
    """(playlist title, [full tracks]) for a playlist/set URL.

    A plain single-video URL yields a one-track list; anything with no
    usable entries raises ValueError.
    """
    limit = max(1, min(50, int(limit or 30)))

    def run(attempt):
        opts = {
            "socket_timeout": 10,
            "retries": 1,
            "noplaylist": False,
            "extract_flat": "in_playlist",
            "playlist_items": f"1:{limit}",
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
        }
        with ytdlp_client.open_ydl(url, opts, attempt) as ydl:
            return ydl.extract_info(url, download=False, process=False) or {}

    info = ytdlp_client.run_with_attempts(url, run)
    title = str(info.get("title") or "").strip()
    entries = info.get("entries")

    tracks = []
    if entries:
        for entry in entries:
            # Flat entries can still be nested playlists; skip those.
            if isinstance(entry, dict) and entry.get("entries"):
                continue
            track = track_from_playlist_entry(entry)
            if track:
                tracks.append(normalize_track(track))
            if len(tracks) >= limit:
                break
    if not tracks and not entries:
        track = track_from_playlist_entry(info)
        if track:
            tracks.append(normalize_track(track))
    if not tracks:
        raise ValueError("no playable tracks found in this playlist")
    if not title:
        title = (tracks[0].get("title") or "Playlist") if len(tracks) == 1 else "Playlist"
    return title[:200], tracks
