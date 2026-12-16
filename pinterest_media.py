"""Pinterest video extraction.

yt-dlp's Pinterest extractor only handles *some* video pins and frequently
hits Pinterest's fake-404 issue (#13554), and image pins have no video
formats at all. This module provides a bounded, cookie-free fallback that
reads the pin page itself:

  * ``is_pinterest_url`` — pin.it / pinterest.<tld> detection
  * ``pinterest_media_url`` — best media URL of a pin: direct MP4 variants
    from the embedded ``__PWS_DATA__``/``__PIN_JSON_DATA__`` JSON (preferred,
    highest resolution ≤1080p) or an m3u8 manifest when only HLS exists.

Everything is best-effort with explicit timeouts: a failed probe returns
``None`` (the caller falls back to the photo probe / cobalt / yt-dlp) and
never raises out of the bot's worker threads.
"""

import json
import logging
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger("musics.pinterest_media")

_TIMEOUT = (8, 20)  # (connect, read) seconds — every network call is bounded

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Direct video files Pinterest serves from its CDN.
_MP4_RE = re.compile(r'https://[^"\'\\\s]+?\.mp4(?:\?[^"\'\\\s]*)?', re.I)
_M3U8_RE = re.compile(r'https://[^"\'\\\s]+?\.m3u8(?:\?[^"\'\\\s]*)?', re.I)
# Pin pages embed their state as JSON inside a <script> tag.
_DATA_RE = re.compile(
    r'<script[^>]*id="__(?:PWS|PIN)_DATA__"[^>]*>(?P<json>.*?)</script>',
    re.S)

MAX_HEIGHT = 1080  # never pick a 4K variant — Telegram caps at 50 MB


def is_pinterest_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https"):
        return False
    if host in ("pin.it", "www.pin.it"):
        return True
    # pinterest.com, pinterest.co.uk, br.pinterest.com, www.pinterest.ru …
    # (at most two labels after "pinterest." so pinterest.com.evil.test fails)
    return bool(re.fullmatch(r"(?:[\w-]+\.)?pinterest\.[a-z]{2,}(?:\.[a-z]{2,})?", host))


def _walk_json(node, found):
    """Collect every string value that looks like a Pinterest video URL."""
    if isinstance(node, dict):
        for value in node.values():
            _walk_json(value, found)
    elif isinstance(node, list):
        for value in node:
            _walk_json(value, found)
    elif isinstance(node, str):
        if ".mp4" in node or ".m3u8" in node:
            if node.startswith("http"):
                found.add(node)
            else:
                match = re.search(r'https?://[^"\s]+', node)
                if match:
                    found.add(match.group(0))


def _height_of(url):
    """Variant height from the URL path (…/720p.mp4, …/v_720p…) or 0."""
    match = re.search(r"/(\d{3,4})p", url)
    if match:
        return int(match.group(1))
    match = re.search(r"v_(\d{3,4})", url)
    return int(match.group(1)) if match else 0


def _best(urls, allow_hls=True):
    """Highest-resolution direct MP4 ≤ MAX_HEIGHT; fall back to m3u8."""
    mp4s = [u for u in urls if ".mp4" in u.lower()]
    mp4s = [u for u in mp4s if _height_of(u) <= MAX_HEIGHT] or mp4s
    if mp4s:
        return max(mp4s, key=_height_of)
    if allow_hls:
        manifests = [u for u in urls if ".m3u8" in u.lower()]
        if manifests:
            return max(manifests, key=_height_of)
    return None


def pinterest_media_url(url, session=None, timeout=_TIMEOUT):
    """Best video URL of a pin, or None.

    Tries the pin page JSON first (works anonymously for public pins and
    survives Pinterest's fake-404 API responses), then a plain HTML regex
    scan of the same page. Every request uses `timeout`.
    """
    sess = session or requests.Session()
    try:
        resp = sess.get(url, headers={"User-Agent": _UA, "Accept-Language": "en"},
                        timeout=timeout, allow_redirects=True)
        if resp.status_code >= 400:
            log.info("Pinterest pin page HTTP %s", resp.status_code)
            return None
        html_text = resp.text
    except Exception as e:  # never raise out of the bot's worker threads
        log.info("Pinterest pin page fetch failed (%s)", type(e).__name__)
        return None

    candidates = set()
    for match in _DATA_RE.finditer(html_text):
        try:
            _walk_json(json.loads(match.group("json")), candidates)
        except ValueError:
            continue
    if not candidates:  # page layout changed — plain scan still often works
        candidates.update(_MP4_RE.findall(html_text))
        candidates.update(_M3U8_RE.findall(html_text))
    if not candidates:
        return None
    best = _best(sorted(candidates))
    if best:
        log.info("Pinterest fallback found %s", "m3u8" if ".m3u8" in best else "mp4")
    return best
