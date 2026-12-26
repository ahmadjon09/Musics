"""Lyrics via lrclib.net (free, no API key) — port of legacy fetch_lyrics."""

import logging

import requests

from .cache_mem import CACHE
from .textutil import strip_emojis

log = logging.getLogger("kuyim.lyrics")

_HEADERS = {"User-Agent": "Kuyim audio engine (https://github.com/ahmadjon09/Musics)"}
_http = requests.Session()
_http.headers.update(_HEADERS)
_http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=2))


def fetch_lyrics(artist="", title="", query=""):
    """Plain lyrics; returns (text, artist, title) or None."""
    artist, title, query = strip_emojis(artist), strip_emojis(title), strip_emojis(query)
    key = "lyrics:" + (query or f"{artist}|{title}").lower()
    cached = CACHE.get(key, ttl=7 * 24 * 60 * 60)
    if cached is not None:
        return tuple(strip_emojis(p) for p in cached) if cached else None
    attempts = [{"q": query}] if query else [
        {"track_name": title, "artist_name": artist},
        {"q": f"{artist} {title}"},
    ]
    found = None
    for params in attempts:
        if not any(params.values()):
            continue
        try:
            r = _http.get("https://lrclib.net/api/search", params=params, timeout=10)
            items = r.json() if r.ok else []
        except (requests.RequestException, ValueError):
            items = []
        hit = next((i for i in items if i.get("plainLyrics")), None)
        if hit:
            found = (strip_emojis(hit["plainLyrics"]),
                     strip_emojis(hit.get("artistName") or artist),
                     strip_emojis(hit.get("trackName") or title))
            break
    CACHE.set(key, list(found) if found else [], ttl=7 * 24 * 60 * 60)
    return found
