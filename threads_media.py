"""Threads (threads.net / threads.com) media support.

Neither cobalt (no Threads service), yt-dlp (the Threads extractor PR
was closed unmerged) nor gallery-dl extracts Threads posts. Public
Threads pages, however, embed the post's Instagram-graph JSON server
side: every carousel child carries either ``video_versions`` (first
entry = best variant) or ``image_versions2`` candidates (first entry =
largest). Reading those in document order reconstructs the post.

Bounded and best-effort: private/login-gated posts simply yield no
usable media and the caller shows the generic download error. The scan
window starts at the main media object and avatar-sized ``t51.2885-15``
URLs (profile pictures, also embedded in the page) are excluded.
"""

import logging
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger("musics.threads_media")

_THREADS_HOSTS = ("threads.net", "threads.com", "www.threads.net", "www.threads.com")
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_VIDEO_RE = re.compile(r'"video_versions"\s*:\s*\[\{"url":"([^"]+)"')
_IMAGE_RE = re.compile(r'"image_versions2"\s*:\s*\{"candidates":\[{"width":\d+,"height":\d+,"url":"([^"]+)"')
# Anchor: prefer scanning from the main media object when present.
_ANCHOR_RE = re.compile(r'"(?:xdt_)?shortcode_media"|"media_or_ad"')


def is_threads_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _THREADS_HOSTS:
        return False
    path = parsed.path or ""
    return "/post/" in path or path.startswith("/t/")


def _unescape(raw):
    return raw.replace("\\/", "/").replace("\\u0026", "&")


def _is_post_media_url(url):
    if not url.startswith("https://"):
        return False
    if "t51.2885-15" in url:  # profile-picture CDN path, never post media
        return False
    return any(mark in url for mark in ("scontent", "cdninstagram", "fbcdn"))


def threads_media_urls(url, session=None, timeout=(8, 25), max_items=30):
    """Ordered media URLs (photos/videos) of a public Threads post, or []."""
    if not is_threads_url(url):
        return []
    try:
        resp = (session or requests.Session()).get(
            url, headers={"User-Agent": _UA, "Accept-Language": "en"},
            timeout=timeout, allow_redirects=True)
        text = resp.text or ""
    except Exception as e:
        log.info("Threads page fetch failed (%s)", type(e).__name__)
        return []
    anchor = _ANCHOR_RE.search(text)
    window = text[anchor.start():anchor.start() + 300_000] if anchor else text
    found = []
    for pattern in (_VIDEO_RE, _IMAGE_RE):
        for match in pattern.finditer(window):
            found.append((match.start(), _unescape(match.group(1))))
    found.sort()
    out, seen = [], set()
    for _, media_url in found:
        if media_url in seen or not _is_post_media_url(media_url):
            continue
        seen.add(media_url)
        out.append(media_url)
        if len(out) >= max_items:
            break
    return out
