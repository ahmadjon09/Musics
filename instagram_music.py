"""Instagram music attribution for photo posts and carousels.

Instagram's own embed page publishes ``clips_music_attribution_info`` (song
title, artist, whether it is the original audio) for reels and video slides —
with no login. The bot uses it to answer "🎵 Find the music" for Instagram
posts *directly* (via a search for the named track), instead of always
falling back to audio fingerprinting, which cannot work for photo posts.

Parsing strategy (research: mayur-nimbalkar/Echo-Music-Sync PR #16, which reads
the attribution from the embed page):
  1. Fetch the embed page.
  2. Regex for ``"clips_music_attribution_info"`` blocks and try JSON-decoding
     them at 0-5 escaping levels (the payload is stringified 1-3 times).
  3. A carousel yields several blocks (one per video slide); the first
     *non-placeholder* attribution wins.
"""

import html
import json
import logging
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger("musics.instagram_music")

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Accept": "text/html,application/json,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

_VALID_PATH = re.compile(r"^/(?:p|reel|reels|tv|stories)/(?P<shortcode>[\w-]+)")

# Song names Instagram prints even when no track is attached.
_PLACEHOLDERS = re.compile(
    r"(?i)^(original audio|original sound|original|audio|sound|music|song|track|instagram|media)\.?$")


def shortcode_from_url(url):
    """Extract the shortcode from a public Instagram post/reel/story URL."""
    parsed = urlparse(url or "")
    if not parsed.scheme or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if host != "instagram.com" and not host.endswith(".instagram.com"):
        return None
    m = _VALID_PATH.match(parsed.path or "")
    return m.group("shortcode") if m else None


def _decode_attribution(raw):
    """Parse one JSON-ish attribution payload at any escaping level."""
    current = raw.strip()
    for _ in range(6):
        try:
            obj = json.loads(current)
        except Exception:
            break
        if isinstance(obj, dict):
            return obj
        # unwrap a JSON string
        if isinstance(obj, str):
            current = obj
            continue
        return None
    else:
        return None
    # last resort: html-unescape and retry once
    try:
        current = html.unescape(current)
        obj = json.loads(current)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _balanced_object(text, start):
    """Return the object substring starting at `start` (a '{') with balanced braces."""
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def extract_attributions(page_html):
    """All clips_music_attribution_info blocks found in an embed page."""
    out = []
    if not page_html:
        return out
    for m in re.finditer(r"clips_music_attribution_info", page_html):
        brace = page_html.find("{", m.end())
        if brace == -1:
            continue
        raw = _balanced_object(page_html, brace)
        if not raw:
            continue
        obj = _decode_attribution(raw)
        if isinstance(obj, dict):
            out.append(obj)
    return out


def parse_attributions(items):
    """Normalize raw attribution blocks into music-track dicts."""
    tracks = []
    seen = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        song = (item.get("song_name") or "").strip()
        artist = (item.get("artist_name") or "").strip()
        uses_original = bool(item.get("uses_original_audio"))
        if not song or _PLACEHOLDERS.match(song):
            continue
        key = (song.lower(), artist.lower())
        if key in seen:
            continue
        seen.add(key)
        tracks.append({"title": song, "artist": artist or None, "uses_original_audio": uses_original})
    return tracks


def fetch_embed_music(url, session=None, timeout=20):
    """Return the music attribution for an Instagram post, or None.

    Works through the public embed page; no login or cookies are required.
    """
    shortcode = shortcode_from_url(url)
    if not shortcode:
        return None
    type_part = "reel" if "/reel" in (urlparse(url).path or "") else "p"
    embed_url = f"https://www.instagram.com/{type_part}/{shortcode}/embed/"
    try:
        resp = (session or requests.Session()).get(
            embed_url, headers=_HEADERS, timeout=timeout)
        resp.raise_for_status()
    except Exception as e:
        log.info("Instagram embed fetch failed (%s)", type(e).__name__)
        return None
    return parse_attributions(extract_attributions(resp.text)) or None


def music_in_post(url, session=None):
    """List of tracks attached to an Instagram post (empty list if none)."""
    tracks = fetch_embed_music(url, session=session)
    return tracks or []


def best_track_in_post(url, session=None):
    """The first (best) attribution for a post, or None."""
    tracks = music_in_post(url, session=session)
    return tracks[0] if tracks else None
