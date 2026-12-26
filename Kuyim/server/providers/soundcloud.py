"""SoundCloud provider: direct api-v2 search (fast path) + track refetch.

Ported from legacy app.py: client_id scraping, authenticated/guest
sessions scoped so the OAuth cookie never leaves *.soundcloud.com,
paginated search that replaces preview/protected hits, yt-dlp's own
SoundcloudSearch extractor as the client_id fallback.
"""

import logging
import re
import threading
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, urlparse

import requests

from . import config
from .cache_mem import CACHE
from .textutil import strip_emojis
from .tracks import is_downloadable, normalize_track, track_from_api

log = logging.getLogger("kuyim.soundcloud")

SC_API = "https://api-v2.soundcloud.com"


def parse_cookies(raw):
    """Parse a browser Cookie header; never log its contents."""
    raw = (raw or "").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()
    if not raw or "\n" in raw or "\r" in raw:
        return {}
    try:
        parsed = SimpleCookie()
        parsed.load(raw)
        return {name: m.value for name, m in parsed.items()}
    except CookieError:
        log.warning("Invalid SOUNDCLOUD_COOKIE; continuing without cookies")
        return {}


SC_COOKIES = parse_cookies(config.SOUNDCLOUD_COOKIE)

http = requests.Session()
http.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Origin": "https://soundcloud.com",
    "Referer": "https://soundcloud.com/",
})
for _name, _value in SC_COOKIES.items():
    # Cookies must not be sent to CDN hosts or other services.
    http.cookies.set(_name, _value, domain=".soundcloud.com", path="/", secure=True)
http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=64, max_retries=2))

sc_guest_http = requests.Session()
sc_guest_http.headers.update(http.headers)
sc_guest_http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=2))

_client_id = None
_client_id_lock = threading.Lock()


def client_id(refresh=False):
    """SoundCloud web client_id, scraped from the site JS (same as yt-dlp)."""
    global _client_id
    with _client_id_lock:
        if _client_id and not refresh:
            return _client_id
        if not refresh and (cached := CACHE.get("sc_client_id")):
            _client_id = cached
            return cached
        page = http.get("https://soundcloud.com/", timeout=15).text
        for src in reversed(re.findall(r'<script[^>]+src="([^"]+)"', page)):
            try:
                js = http.get(src, timeout=15).text
            except requests.RequestException:
                continue
            if m := re.search(r'client_id\s*:\s*"([0-9a-zA-Z]{32})"', js):
                _client_id = m.group(1)
                CACHE.set("sc_client_id", _client_id)
                return _client_id
        raise RuntimeError("Could not get a SoundCloud client_id")


def api_get(url, *, _guest=False, **params):
    parsed_url = urlparse(url)
    host = (parsed_url.hostname or "").lower()
    token = (SC_COOKIES.get("oauth_token") if not _guest and parsed_url.scheme == "https"
             and host == "api-v2.soundcloud.com" else None)
    # Retry a rejected login anonymously, then refresh an expired client_id.
    response = None
    for refresh in (False, True):
        params["client_id"] = client_id(refresh=refresh)
        for authenticated in ((True, False) if token else (False,)):
            headers = {"Authorization": f"OAuth {token}"} if authenticated else {}
            session = sc_guest_http if _guest or (token and not authenticated) else http
            response = session.get(url, params=params, headers=headers, timeout=15)
            if response.status_code not in (401, 403):
                response.raise_for_status()
                return response.json()
        if refresh and response is not None:
            response.raise_for_status()
    return response.json()


def _tracks_from_collection(collection, guest=False):
    tracks = [track_from_api(i) for i in collection or []
              if isinstance(i, dict) and i.get("id") and i.get("permalink_url")]
    if guest:
        for track in tracks:
            track["auth_mode"] = "guest"
            track["id"] = "sg_" + track["soundcloud_id"]
    return [normalize_track(t) for t in tracks if is_downloadable(t, SC_COOKIES)]


def _next_params(next_href, query, page_size):
    """Follow only SoundCloud search pagination; never send OAuth off-host."""
    try:
        parsed = urlparse(next_href)
        if (parsed.scheme != "https" or parsed.hostname != "api-v2.soundcloud.com"
                or parsed.port not in (None, 443) or parsed.username or parsed.password
                or parsed.path.rstrip("/") != "/search/tracks"):
            return None
        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    except (TypeError, ValueError):
        return None
    params.pop("client_id", None)
    params.pop("oauth_token", None)
    params.update(q=query, limit=page_size, linked_partitioning=1, app_locale="en")
    return params


def _search_pages(query, limit, fetch, guest=False):
    """Fetch up to SC_SEARCH_PAGES pages to replace preview/protected hits."""
    page_size = min(200, max(50, limit * 5))
    params = {"q": query, "limit": page_size, "offset": 0, "linked_partitioning": 1, "app_locale": "en"}
    tracks, seen, seen_pages = [], set(), set()
    for _ in range(config.SC_SEARCH_PAGES):
        page_key = tuple(sorted((str(k), str(v)) for k, v in params.items()))
        if page_key in seen_pages:
            break
        seen_pages.add(page_key)
        try:
            data = fetch(params)
        except Exception:
            if not tracks:
                raise
            log.warning("SoundCloud search page failed; keeping earlier results")
            break
        collection = data.get("collection") or []
        for track in _tracks_from_collection(collection, guest=guest):
            if track["id"] not in seen:
                tracks.append(track)
                seen.add(track["id"])
                if len(tracks) >= limit:
                    return tracks
        next_href = data.get("next_href")
        params = _next_params(next_href, query, page_size) if next_href else None
        if not collection or not params:
            break
    return tracks


def _search_api(query, limit, guest=False):
    return _search_pages(query, limit, lambda p: api_get(f"{SC_API}/search/tracks", _guest=guest, **p), guest=guest)


def _search_ytdlp(query, limit):
    """Fallback pagination through yt-dlp's SoundcloudSearch extractor."""
    from . import ytdlp_client

    def run(attempt):
        with ytdlp_client.open_ydl("https://soundcloud.com/",
                                   {"quiet": True, "no_warnings": True}, attempt,
                                   sc_cookies=SC_COOKIES) as ydl:
            ie = ydl.get_info_extractor("SoundcloudSearch")
            ie.initialize()
            return _search_pages(query, limit, lambda params: ie._call_api(
                f"{SC_API}/search/tracks", query, query=params, headers=getattr(ie, "_HEADERS", {})))
    return ytdlp_client.run_with_attempts("https://soundcloud.com/", run, sc_cookies=SC_COOKIES)


def search(query, limit=config.SEARCH_LIMIT):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    from .tracks import soundcloud_cookie_scope

    key = f"scsearch:{soundcloud_cookie_scope(SC_COOKIES)}:{limit}:{query.lower()}"
    cached = CACHE.get(key, ttl=config.SEARCH_CACHE_TTL)
    if cached is not None:
        available = [t for t in cached if is_downloadable(t, SC_COOKIES)]
        if len(available) == len(cached):
            return [normalize_track(dict(t)) for t in available[:limit]]
    try:
        tracks = _search_api(query, limit)
    except Exception as e:
        log.warning("SoundCloud API search failed (%s), falling back to yt-dlp", type(e).__name__)
        tracks = _search_ytdlp(query, limit)
    if SC_COOKIES.get("oauth_token") and len(tracks) < limit:
        try:
            guest_tracks = _search_api(query, limit, guest=True)
            seen = {t.get("soundcloud_id", t["id"]) for t in tracks}
            for track in guest_tracks:
                sc_id = track.get("soundcloud_id", track["id"])
                if sc_id not in seen:
                    tracks.append(track)
                    seen.add(sc_id)
                    if len(tracks) >= limit:
                        break
        except Exception as e:
            log.info("Guest SoundCloud search unavailable (%s)", type(e).__name__)
    CACHE.set(key, tracks, ttl=config.SEARCH_CACHE_TTL)
    return tracks


def get_track_by_id(sc_id, guest=False):
    try:
        track = track_from_api(api_get(f"{SC_API}/tracks/{sc_id}", _guest=guest))
    except Exception as e:
        log.info("SoundCloud track refetch failed (%s)", type(e).__name__)
        return None
    if guest:
        track["auth_mode"] = "guest"
        track["id"] = "sg_" + track["soundcloud_id"]
    return normalize_track(track)


def related(track, limit=config.SEARCH_LIMIT):
    """SoundCloud /tracks/{id}/related, cached briefly."""
    sc_id = track.get("soundcloud_id") or re.sub(r"\D", "", str(track.get("id") or ""))
    if not sc_id:
        return []
    guest = track.get("auth_mode") == "guest"
    key = f"related:{'guest' if guest else 'auth'}:{sc_id}:{limit}"
    cached = CACHE.get(key, ttl=config.SEARCH_CACHE_TTL)
    if cached is None:
        data = api_get(f"{SC_API}/tracks/{sc_id}/related", _guest=guest, limit=limit * 2, offset=0)
        cached = [t for t in _tracks_from_collection(data.get("collection"), guest=guest)][:limit]
        CACHE.set(key, cached, ttl=config.SEARCH_CACHE_TTL)
    return [normalize_track(dict(t)) for t in cached if is_downloadable(t, SC_COOKIES)]
