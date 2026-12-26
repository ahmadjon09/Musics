"""X.com (Twitter) media support.

The bot previously relied on cobalt alone for X posts, which means:
  * video posts went through cobalt (best-effort, "may not be 100% reliable")
  * photo posts failed outright — yt-dlp's Twitter extractor deliberately
    raises "No video could be found in this tweet" for photo-only posts.

This module adds:
  * ``is_x_url`` — tweet/status/post detection (x.com, twitter.com, mobile
    and www subdomains)
  * ``x_format()`` — a format string tuned for X's HLS/MP4 variant mix,
    preferring the highest-bitrate direct MP4 ≤720p for Telegram
  * ``x_media_variants`` — best-bitrate MP4 variants of a tweet's video AND
    its GIF (``media.gif``; X stores GIFs as silent MP4s) via the public
    fxtwitter API, used when yt-dlp finds no formats (fallback only)
  * ``x_photo_urls_fx`` — the tweet's photos in order via fxtwitter
    (``media.photos``, full-size) — the reliable multi-photo carousel path
  * ``x_photo_urls`` — best-effort photos for photo-only posts (oEmbed
    thumbnail + the status page's pbs.twimg.com image URLs), used only as a
    fallback when no video can be extracted. This is explicitly *best
    effort*: cobalt remains the primary route for X media.
"""

import logging
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger("musics.x_media")

_X_HOSTS = ("x.com", "twitter.com", "mobile.x.com", "mobile.twitter.com",
            "www.x.com", "www.twitter.com")

# A single tweet status URL (or i/web status); ?s=/#1/truncated variants are fine.
_X_URL_RE = re.compile(r"^/(?:[\w-]+)/status/(?P<id>\d+)")


def is_x_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https"):
        return False
    if host not in _X_HOSTS and not any(host.endswith("." + d) for d in _X_HOSTS):
        return False
    path = parsed.path or ""
    return bool(_X_URL_RE.match(path))


def tweet_id(url):
    parsed = urlparse(url or "")
    m = _X_URL_RE.match(parsed.path or "")
    return m.group("id") if m else None


def x_format(requested=None):
    """Format string for X/Twitter: highest-quality direct MP4 ≤720p first.

    X offers both direct http-* MP4 variants and m3u8 HLS variants; the plain
    ``bv*+ba`` merge is unsupported for m3u8, so fall back to a single ``b``.
    The order prefers the best bitrate available within the Telegram-friendly
    720p cap (avc1 plays natively), then any ≤720p MP4, then HLS, then the
    best remaining stream.
    """
    return ("bv*[height<=720][ext=mp4][vcodec^=avc1]/b[height<=720][ext=mp4]/"
            "bv*[height<=720]/b[height<=720]/b")


def x_format_sort():
    """yt-dlp ``format_sort`` for X: resolution, then real bitrate, direct
    HTTP protocol before HLS — used together with :func:`x_format`."""
    return ["res", "vbr", "proto:http", "-proto:m3u8"]


# Public fxtwitter API: JSON with every video variant + its bitrate.
_FXTWITTER_API = "https://api.fxtwitter.com/status/{tweet_id}"


def _fxtwitter_status(url, session=None, timeout=(8, 15)):
    """Raw fxtwitter status payload (``{"tweet": {...}}``) or ``{}``.

    Shared by the video-variant and photo readers. Bounded and
    best-effort: any failure logs and returns ``{}``.
    """
    tid = tweet_id(url)
    if not tid:
        return {}
    try:
        resp = (session or requests.Session()).get(
            _FXTWITTER_API.format(tweet_id=tid),
            headers={"User-Agent": "Mozilla/5.0 (compatible; MusicsBot/1.0)"},
            timeout=timeout)
        return resp.json() or {}
    except Exception as e:
        log.info("fxtwitter API failed (%s)", type(e).__name__)
        return {}


def x_media_variants(url, session=None, timeout=(8, 15)):
    """Every downloadable video/GIF variant of a tweet via the fxtwitter API.

    Returns ``[{"url", "bitrate", "gif"}]`` best-first (highest bitrate
    wins — X labels variants 256k/832k/2176k…). X stores GIFs as silent
    MP4s (media type ``animated_gif``, bitrate 0) and fxtwitter surfaces
    them under ``media.gif`` while real videos live under ``media.video``;
    both are read here, and both variant shapes (``content_type`` /
    ``type``) are accepted. Bounded and best-effort: any failure logs and
    returns an empty list so the caller can continue with the photo
    fallback / yt-dlp / cobalt.
    """
    data = _fxtwitter_status(url, session=session, timeout=timeout)
    if not data:
        return []
    media = ((data.get("tweet") or {}).get("media") or {})
    out = []
    for section, is_gif in (("video", False), ("gif", True)):
        variants = (media.get(section) or {}).get("variants") or []
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            ctype = (variant.get("content_type") or variant.get("type") or "")
            if ctype.split(";")[0].strip().lower() not in ("video/mp4", ""):
                continue
            video_url = variant.get("url")
            if not video_url or ".mp4" not in video_url:
                continue
            try:
                bitrate = int(variant.get("bitrate") or 0)
            except (TypeError, ValueError):
                bitrate = 0
            out.append({"url": video_url, "bitrate": bitrate, "gif": is_gif})
    out.sort(key=lambda item: item["bitrate"], reverse=True)
    return out


def x_photo_urls_fx(url, session=None, timeout=(8, 15)):
    """Ordered full-size photo URLs of a tweet via fxtwitter (``media.photos``).

    This is the reliable multi-photo path: the status-page HTML scrape
    (``x_photo_urls``) depends on X serving image URLs server-side, which
    it no longer does consistently, while fxtwitter always lists every
    attachment in order. pbs.twimg.com URLs get ``name=orig`` appended
    when they carry no size parameter, so carousels arrive full-size.
    Returns ``[]`` on any failure.
    """
    data = _fxtwitter_status(url, session=session, timeout=timeout)
    media = ((data.get("tweet") or {}).get("media") or {})
    out = []
    for photo in media.get("photos") or []:
        if not isinstance(photo, dict):
            continue
        url = photo.get("url") or ((photo.get("formats") or {}).get("jpeg"))
        if not url:
            continue
        if "pbs.twimg.com" in url and "name=" not in url:
            url += ("&" if "?" in url else "?") + "name=orig"
        out.append(url)
    return out


def x_video_urls(url, session=None, timeout=(8, 15)):
    """``[(mp4_url, bitrate), …]`` best-first — compat wrapper."""
    return [(v["url"], v["bitrate"])
            for v in x_media_variants(url, session=session, timeout=timeout)]


_OEM_URL_RE = re.compile(r"https?://(?:pbs\.twimg\.com|video\.twimg\.com)/[^\s\"'<>]+")


def oembed_thumbnail(url, session=None, timeout=15):
    """One thumbnail via X's oEmbed endpoint (no login, no cookies)."""
    try:
        resp = (session or requests.Session()).get(
            "https://publish.twitter.com/oembed",
            params={"url": url, "omit_script": "true"},
            timeout=timeout)
        data = resp.json()
        return data.get("thumbnail_url") or None
    except Exception as e:
        log.info("X oEmbed failed (%s)", type(e).__name__)
        return None


def status_page_images(url, session=None, timeout=20, max_images=10):
    """Photo-only posts: scan the status page HTML for twimg image URLs.

    Bounded and best-effort — used only when yt-dlp reports no video formats.
    """
    try:
        page_url = url if "/status/" in url else None
        if not page_url:
            return []
        resp = (session or requests.Session()).get(
            page_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
                "Accept": "text/html,application/json,*/*",
            },
            timeout=timeout)
        html_text = resp.text
    except Exception as e:
        log.info("X status page fetch failed (%s)", type(e).__name__)
        return []
    candidates = []
    for m in _OEM_URL_RE.finditer(html_text):
        u = m.group(0)
        # og:image / twitter:image within the page; keep images over 100 KB of px
        if any(x in u for x in ("amplify_video_thumb", "profile_images")):
            continue
        candidates.append(u)
    # dedupe, keep order, drop the tweet avatar/profile images
    seen = set()
    out = []
    for u in candidates:
        if u in seen or "profile" in u.lower():
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= max_images:
            break
    return out


def x_photo_urls(url, session=None):
    """Best-effort photo URLs for a photo-only X post."""
    imgs = status_page_images(url, session=session)
    if imgs:
        return imgs
    thumb = oembed_thumbnail(url, session=session)
    return [thumb] if thumb else []
