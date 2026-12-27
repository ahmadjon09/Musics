"""X.com (Twitter) media support.

Download routes for X in 2026-12, in the order the bot tries them:
  1. cobalt picker/tunnel (when a cobalt instance is configured)
  2. yt-dlp's twitter extractor (guest GraphQL; drops photo media by design)
  3. ``x_media_entries`` below — the fxtwitter status APIs + VxTwitter
  4. gallery-dl's twitter extractor (only with a configured cookie jar)

Why the status APIs matter: X's own syndication endpoint
(cdn.syndication.twimg.com) now answers 403 to everyone, yt-dlp falls back
to it whenever its GraphQL route is blocked, and yt-dlp never returns
photo attachments at all. The public mirror APIs are the reliable source
for the full attachment list, in post order:
  * FxTwitter v2 (``api.fxtwitter.com/2/status/<id>``) — ``media.all``
    mixes photos/videos/GIFs in order, videos carry every mp4 variant
    with bitrates; the legacy ``/status/<id>`` shape (``tweet.media``)
    is still accepted.
  * VxTwitter (``api.vxtwitter.com/status/<id>``) — still resolves some
    age-gated posts FxTwitter now answers 404/401 to; single best mp4
    per video instead of a variant list.

This module adds:
  * ``is_x_url`` — tweet/status/post detection (x.com, twitter.com, mobile
    and www subdomains)
  * ``x_format()`` — a format string tuned for X's HLS/MP4 variant mix,
    preferring the highest-bitrate direct MP4 ≤720p for Telegram
  * ``x_media_entries`` — ordered attachments (photo/video/gif) from the
    mirror APIs above; the one reader the app fallback uses
  * ``x_media_variants`` / ``x_photo_urls_fx`` — compat views over the
    entries (best-first video variants / ordered full-size photos)
  * ``x_photo_urls`` — best-effort photos for photo-only posts (oEmbed
    thumbnail + the status page's pbs.twimg.com image URLs), last resort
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


_API_UA = {"User-Agent": "Mozilla/5.0 (compatible; MusicsBot/1.0)"}
# Mirror status APIs, best (richest payload) first. Both are public,
# keyless and rate-limited per IP rather than authenticated.
_FXTWITTER_V2_API = "https://api.fxtwitter.com/2/status/{tweet_id}"
_FXTWITTER_API = "https://api.fxtwitter.com/status/{tweet_id}"
_VXTWITTER_API = "https://api.vxtwitter.com/status/{tweet_id}"


def _fetch_json(api_fmt, tid, session, timeout):
    """One mirror-API GET → parsed JSON dict, or {} on any failure."""
    try:
        resp = (session or requests.Session()).get(
            api_fmt.format(tweet_id=tid), headers=_API_UA, timeout=timeout)
        return resp.json() or {}
    except Exception as e:
        log.info("X mirror API failed (%s)", type(e).__name__)
        return {}


def _fxtwitter_status(url, session=None, timeout=(8, 15)):
    """Normalized fxtwitter status object (v2 ``status`` or legacy
    ``tweet``), or ``{}``. Bounded and best-effort: any failure logs and
    returns ``{}`` so the caller can move on to VxTwitter."""
    tid = tweet_id(url)
    if not tid:
        return {}
    for fmt in (_FXTWITTER_V2_API, _FXTWITTER_API):
        data = _fetch_json(fmt, tid, session, timeout)
        status = data.get("status") or data.get("tweet")
        if isinstance(status, dict) and status:
            return status
    return {}


def _orig_photo(url):
    """Full-size pbs.twimg.com URL (append ``name=orig`` when sizeless)."""
    if url and "pbs.twimg.com" in url and "name=" not in url:
        return url + ("&" if "?" in url else "?") + "name=orig"
    return url


def _int_bitrate(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _v2_variants(item):
    """Best-first mp4 variants of a v2 media item (m3u8 entries skipped)."""
    out = []
    for fmt in item.get("formats") or []:
        if not isinstance(fmt, dict):
            continue
        if (fmt.get("container") or "").lower() == "m3u8":
            continue
        url = fmt.get("url")
        if url and ".mp4" in url:
            out.append({"url": url, "bitrate": _int_bitrate(fmt.get("bitrate"))})
    if not out and item.get("url") and ".mp4" in item["url"]:
        out.append({"url": item["url"], "bitrate": 0})
    out.sort(key=lambda v: v["bitrate"], reverse=True)
    return out


def _legacy_variants(section):
    """Best-first mp4 variants of a legacy media.video/gif section."""
    out = []
    for variant in (section or {}).get("variants") or []:
        if not isinstance(variant, dict):
            continue
        ctype = (variant.get("content_type") or variant.get("type") or "")
        if ctype.split(";")[0].strip().lower() not in ("video/mp4", ""):
            continue
        url = variant.get("url")
        if url and ".mp4" in url:
            out.append({"url": url, "bitrate": _int_bitrate(variant.get("bitrate"))})
    if not out and (section or {}).get("url"):
        out.append({"url": section["url"], "bitrate": 0})
    out.sort(key=lambda v: v["bitrate"], reverse=True)
    return out


def _photo_url_of(item):
    if not isinstance(item, dict):
        return None
    return item.get("url") or ((item.get("formats") or {}).get("jpeg"))


def _entries_from_fx(status):
    """Ordered attachments from an fxtwitter status (v2 or legacy shape).

    Each entry: ``{"kind": "photo"|"video"|"gif", "url": best direct url,
    "variants": [{"url", "bitrate"}...] best-first}`` (photos: no variants).
    """
    media = (status or {}).get("media") or {}
    entries = []
    all_items = media.get("all")
    if isinstance(all_items, list) and all_items:
        for item in all_items:
            if not isinstance(item, dict):
                continue
            itype = (item.get("type") or "").lower()
            if itype in ("photo", "image"):
                url = _photo_url_of(item)
                if url:
                    entries.append({"kind": "photo", "url": _orig_photo(url), "variants": []})
            elif itype in ("video", "gif", "animated_gif"):
                variants = _v2_variants(item)
                if variants:
                    entries.append({
                        "kind": "gif" if itype in ("gif", "animated_gif") else "video",
                        "url": variants[0]["url"], "variants": variants})
        if entries:
            return entries
    for photo in media.get("photos") or []:
        url = _photo_url_of(photo)
        if url:
            entries.append({"kind": "photo", "url": _orig_photo(url), "variants": []})
    for section, kind in (("video", "video"), ("gif", "gif")):
        variants = _legacy_variants(media.get(section) or {})
        if variants:
            entries.append({"kind": kind, "url": variants[0]["url"], "variants": variants})
    return entries


def _entries_from_vx(data):
    """Ordered attachments from a VxTwitter payload (``media_extended``)."""
    entries = []
    for item in (data or {}).get("media_extended") or []:
        if not isinstance(item, dict):
            continue
        itype = (item.get("type") or "").lower()
        url = item.get("url")
        if not url:
            continue
        # VxTwitter calls photos "image" (FxTwitter says "photo") — accept
        # both, and fall back to the URL when the type is missing/unknown.
        if itype in ("photo", "image") or (itype not in ("video", "gif", "animated_gif")
                                           and ".mp4" not in url):
            entries.append({"kind": "photo", "url": _orig_photo(url), "variants": []})
        elif itype in ("video", "gif", "animated_gif") or ".mp4" in url:
            entries.append({
                "kind": "gif" if itype in ("gif", "animated_gif") else "video",
                "url": url, "variants": [{"url": url, "bitrate": 0}]})
    if not entries:
        for url in (data or {}).get("mediaURLs") or []:
            if ".mp4" in url:
                entries.append({"kind": "video", "url": url,
                                "variants": [{"url": url, "bitrate": 0}]})
            else:
                entries.append({"kind": "photo", "url": _orig_photo(url), "variants": []})
    return entries


def x_media_entries(url, session=None, timeout=(8, 15)):
    """Ordered attachments of a tweet: fxtwitter (v2, then legacy) first,
    VxTwitter when FxTwitter has nothing (404/401 on some age-gated posts,
    outages, rate limits). ``[]`` when nothing resolves — the caller then
    continues with yt-dlp / cobalt / gallery-dl."""
    status = _fxtwitter_status(url, session=session, timeout=timeout)
    entries = _entries_from_fx(status)
    if entries:
        return entries
    tid = tweet_id(url)
    if not tid:
        return []
    return _entries_from_vx(_fetch_json(_VXTWITTER_API, tid, session, timeout))


def x_media_variants(url, session=None, timeout=(8, 15)):
    """Every downloadable video/GIF variant of a tweet, best-first:
    ``[{"url", "bitrate", "gif"}]`` (highest bitrate wins — X labels
    variants 256k/832k/2176k…). X stores GIFs as silent MP4s (``gif``
    flag); VxTwitter entries carry a single best variant with bitrate 0.
    Bounded and best-effort: returns ``[]`` on any failure."""
    out = []
    for entry in x_media_entries(url, session=session, timeout=timeout):
        if entry["kind"] not in ("video", "gif"):
            continue
        for variant in entry["variants"]:
            out.append({"url": variant["url"], "bitrate": variant["bitrate"],
                        "gif": entry["kind"] == "gif"})
    out.sort(key=lambda item: item["bitrate"], reverse=True)
    return out


def x_photo_urls_fx(url, session=None, timeout=(8, 15)):
    """Ordered full-size photo URLs of a tweet via the mirror APIs.

    This is the reliable multi-photo path: the status-page HTML scrape
    (``x_photo_urls``) depends on X serving image URLs server-side, which
    it no longer does consistently, while the mirrors always list every
    attachment in order. Returns ``[]`` on any failure.
    """
    return [entry["url"] for entry in
            x_media_entries(url, session=session, timeout=timeout)
            if entry["kind"] == "photo"]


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
