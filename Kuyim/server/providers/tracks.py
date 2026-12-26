"""Track dict shapes + provider entry mappers (ported from legacy app.py).

A *full track* (server-internal) may carry provider secrets needed to
fetch its audio later (SoundCloud transcodings + track_authorization).
A *public track* (bot-facing) carries only display fields:

    {id, source, title, artist, duration, cover, url, music_score}

The bot stores public tracks; rehydrate() rebuilds a full track from a
public one (SoundCloud: refetch by id; YouTube: the URL is enough).
"""

import hashlib
import re

from . import config
from .cache_mem import CACHE
from .textutil import split_artist_title, strip_emojis
from . import ytdlp_client

NON_MUSIC_RE = re.compile(
    r"(?i)(?<!\w)(?:tutorials?|lessons?|lectures?|podcasts?|interviews?|vlogs?|"
    r"webinars?|courses?|dars(?:lar|lik)?|saboq|maruza|ma['’]?ruza|"
    r"урок\w*|лекци\w*|подкаст\w*|интервью|обучени\w*|"
    r"shorts?|prank|reaction|news|новост\w*|документал\w*|documentar\w*|"
    r"gameplay|let'?s\s*play|walkthrough|unboxing|review|обзор\w*|разбор|"
    r"прохождение|мультфильм|multfilm|full\s+movie|полнометраж\w*|audiobook|"
    r"аудиокниг\w*|asmr|episode|выпуск\s*\d+|серия|seriya)(?!\w)"
)

MUSIC_HINT_RE = re.compile(
    r"(?i)(official\s+(?:music\s+)?video|official\s+audio|music\s+video|"
    r"lyric(?:s)?\s+video|lyrics?|\(audio\)|\[audio\]|audio\s+only)"
)


def is_music_video(title, duration):
    """Search-only filter: audio-length tracks, no tutorials/podcasts/…"""
    if not config.MIN_TRACK_SECONDS <= duration <= config.MAX_YOUTUBE_MUSIC_SECONDS:
        return False
    title = strip_emojis(title)
    if not title or len(title) > 140:
        return False
    return not NON_MUSIC_RE.search(title)


def music_score(entry, raw_title):
    """Official-release signal for YouTube entries (Topic/VEVO +3, …)."""
    channel = (entry.get("channel") or entry.get("uploader") or "")
    channel_l = channel.lower()
    score = 0
    if channel_l.endswith("- topic") or "vevo" in channel_l:
        score += 3
    if MUSIC_HINT_RE.search(raw_title or ""):
        score += 2
    if entry.get("album") or entry.get("artists"):
        score += 1
    if any(str(c).lower() == "music" for c in (entry.get("categories") or []) if c is not None):
        score += 1
    if "shorts" in str(entry.get("original_url") or entry.get("url") or ""):
        score -= 2
    return score


def _is_usable_transcoding(t):
    proto = (t.get("protocol") or "").lower()
    url = (t.get("url") or "").lower().split("?", 1)[0]
    preset = (t.get("preset") or "").lower()
    return bool(url) and not (
        t.get("snipped") or proto.startswith(("ctr-", "cbc-")) or "encrypted" in proto
        or "/encrypted-hls" in url or "/preview/" in url
        or re.search(r"/(?:preview|playlist)/0/30/", url) or preset.startswith("abr")
    )


def _is_opus(t):
    return (t.get("preset") or "").lower().startswith("opus") or "opus" in (t.get("mime") or "").lower()


def pick_transcoding(transcodings):
    """Prefer MP3, then AAC; Opus goes through yt-dlp instead."""

    def rank(t):
        mp3 = "mpeg" in t["mime"].lower() or t["preset"].lower().startswith("mp3")
        progressive = t["protocol"].lower() == "progressive"
        return (0 if mp3 else 2 if _is_opus(t) else 1,
                0 if progressive else 1, 0 if "160" in t["preset"] else 1)

    usable = sorted((t for t in transcodings if _is_usable_transcoding(t)), key=rank)
    return usable[0] if usable else None


def soundcloud_cookie_scope(sc_cookies):
    if sc_cookies:
        return hashlib.sha256(config.SOUNDCLOUD_COOKIE.encode()).hexdigest()[:16]
    return "jar-" + ytdlp_client.youtube_cookie_scope() if config.YTDLP_COOKIE_FILE else "guest"


def unavailable_key(track):
    source = track.get("source", "soundcloud")
    scope = (f"{ytdlp_client.youtube_cookie_scope()}:{ytdlp_client.youtube_egress_scope()}"
             if source == "youtube" else
             "guest" if track.get("auth_mode") == "guest" else soundcloud_cookie_scope(track.get("_sc_cookies")))
    url_hash = hashlib.sha256((track.get("url") or "").encode()).hexdigest()[:24]
    return f"unavailable:{source}:{scope}:{url_hash}"


def mark_unavailable(track):
    CACHE.set(unavailable_key(track), True, ttl=config.UNAVAILABLE_TTL)


def is_downloadable(track, sc_cookies=None):
    if not track.get("url") or not config.MIN_TRACK_SECONDS <= track.get("duration", 0) <= config.MAX_TRACK_SECONDS:
        return False
    probe = dict(track)
    if sc_cookies is not None:
        probe["_sc_cookies"] = sc_cookies
    if CACHE.get(unavailable_key(probe)) is not None:
        return False
    if track.get("source") == "youtube":
        return is_music_video(track.get("name") or track.get("title") or "", track.get("duration", 0))
    if track.get("has_original"):
        return True
    if track.get("policy") == "SNIP":
        return False
    return bool(pick_transcoding(track.get("transcodings") or []))


def track_from_api(item):
    """SoundCloud API item -> full track dict (legacy track_from_api)."""
    user = item.get("user") or {}
    publisher_artist = (item.get("publisher_metadata") or {}).get("artist")
    artist, title = split_artist_title(item.get("title"), user.get("username"),
                                       [publisher_artist] if publisher_artist else None)
    art = item.get("artwork_url") or user.get("avatar_url")
    transcodings = [
        {
            "url": t["url"],
            "preset": t.get("preset") or "",
            "protocol": (t.get("format") or {}).get("protocol") or "",
            "mime": (t.get("format") or {}).get("mime_type") or "",
            "snipped": bool(t.get("snipped")),
        }
        for t in (item.get("media") or {}).get("transcodings") or [] if t.get("url")
    ]
    return {
        "id": str(item.get("id") or ""),
        "soundcloud_id": str(item.get("id") or ""),
        "source": "soundcloud",
        "name": strip_emojis(item.get("title")) or "Unknown title",
        "title": title,
        "artist": artist,
        "duration": int((item.get("full_duration") or item.get("duration") or 0) / 1000),
        "cover": re.sub(r"-[0-9a-z]+\.(jpg|png)$", r"-t500x500.\1", art) if art else None,
        "url": item.get("permalink_url"),
        "auth": item.get("track_authorization"),
        "policy": (item.get("policy") or "").upper(),
        "has_original": bool(item.get("downloadable") and item.get("has_downloads_left")),
        "transcodings": transcodings,
    }


def youtube_track_from_entry(entry):
    """Flat yt-dlp search entry -> full track dict (legacy version)."""
    if not isinstance(entry, dict):
        return None
    video_id = str(entry.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return None
    try:
        duration = int(entry.get("duration") or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 < duration <= config.MAX_TRACK_SECONDS or entry.get("is_live") \
            or entry.get("live_status") in ("is_live", "is_upcoming"):
        return None
    if entry.get("availability") in ("private", "premium_only", "subscriber_only"):
        return None
    raw_entry_title = entry.get("track") or entry.get("title") or ""
    raw_title = strip_emojis(raw_entry_title)
    if not is_music_video(raw_title, duration):
        return None
    artist = entry.get("artist")
    artists = [artist] if artist else entry.get("artists") or None
    if isinstance(artists, str):
        artists = [artists]
    uploader = (entry.get("channel") or entry.get("uploader") or "YouTube").removesuffix(" - Topic")
    artist, title = split_artist_title(raw_title, uploader, artists)
    return {
        "id": "yt_" + video_id, "source": "youtube", "name": raw_title,
        "title": title, "artist": artist, "duration": duration,
        "cover": entry.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "music_score": music_score(entry, raw_entry_title),
    }


PUBLIC_FIELDS = ("id", "source", "title", "artist", "duration", "cover", "url", "music_score")


def public_track(track):
    """Bot-facing shape: display fields only, never provider secrets."""
    return {
        "id": track.get("id") or "",
        "source": track.get("source") or "youtube",
        "title": track.get("title") or track.get("name") or "Unknown title",
        "artist": track.get("artist") or "Unknown artist",
        "duration": int(track.get("duration") or 0),
        "cover": track.get("cover"),
        "url": track.get("url"),
        "music_score": track.get("music_score") or 0,
    }


def normalize_track(track):
    """Fill display defaults + strip emoji on a full track (in place)."""
    for field in ("name", "title", "artist"):
        if field in track:
            track[field] = strip_emojis(track[field])
    track.setdefault("title", "Unknown title")
    track.setdefault("artist", "Unknown artist")
    if not track.get("title"):
        track["title"] = "Unknown title"
    if not track.get("artist"):
        track["artist"] = "Unknown artist"
    return track


def rehydrate(track, sc):
    """Rebuild a downloadable full track from a public one.

    sc: soundcloud module (passed in to avoid a circular import).
    YouTube needs nothing extra (URL + id suffice); SoundCloud full
    tracks expire with their transcodings, so refetch by integer id.
    """
    track = dict(track or {})
    source = track.get("source") or ""
    if source == "youtube":
        track.setdefault("id", "")
        track.setdefault("name", track.get("title") or "")
        return normalize_track(track)
    if source == "soundcloud":
        sc_id = re.sub(r"\D", "", str(track.get("id") or track.get("soundcloud_id") or ""))
        guest = str(track.get("id") or "").startswith("sg_")
        if sc_id:
            fresh = sc.get_track_by_id(sc_id, guest=guest)
            if fresh:
                # Keep any nicer public fields the bot already had.
                for field in ("title", "artist", "cover", "duration"):
                    if track.get(field) and field != "duration":
                        fresh[field] = track[field]
                return fresh
        return normalize_track(track)
    return normalize_track(track)
