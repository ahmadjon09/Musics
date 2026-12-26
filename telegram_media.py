"""Public Telegram post (t.me) media via the web preview pages.

Cobalt has no Telegram service and yt-dlp has no Telegram extractor, but
public channel pages (``t.me/s/<channel>/<post>``) render server-side:
the message's photos are ``tgme_widget_message_photo`` background divs
and its videos are ``tgme_widget_message_video`` elements, each message
wrapped in ``tgme_widget_message_wrap``. We read only the FIRST wrap
(the requested post — replies/comments below it are separate wraps) and
collect media in document order. Private channels have no preview page
and simply yield nothing.
"""

import html as _html
import logging
import re
from urllib.parse import urlparse

import requests

log = logging.getLogger("musics.telegram_media")

_TG_HOSTS = ("t.me", "www.t.me", "telegram.me", "www.telegram.me")
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_POST_RE = re.compile(r"^/(?:s/)?([\w]{3,})/(\d+)$")
_WRAP_RE = re.compile(r'tgme_widget_message_wrap')
_PHOTO_RES = (
    re.compile(r'tgme_widget_message_photo[^>]*style="background-image:url\(\'([^\']+)\'\)"'),
    re.compile(r'style="background-image:url\(\'([^\']+)\'\)"[^>]*tgme_widget_message_photo'),
)
_VIDEO_RES = (
    re.compile(r'class="[^"]*tgme_widget_message_video[^"]*"[^>]*\bsrc="([^"]+)"'),
    re.compile(r'\bsrc="([^"]+)"[^>]*tgme_widget_message_video'),
)
_OG_IMAGE_RE = re.compile(r'property="og:image" content="([^"]+)"')


def is_telegram_post_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _TG_HOSTS:
        return False
    return bool(_POST_RE.match(parsed.path or ""))


def _preview_url(url):
    """Canonical preview form https://t.me/s/<channel>/<post>."""
    parsed = urlparse(url)
    match = _POST_RE.match(parsed.path or "")
    if not match:
        return url
    return f"https://t.me/s/{match.group(1)}/{match.group(2)}"


def _first_message_slice(text):
    """HTML of the first message wrap (the requested post), replies excluded."""
    wraps = [m.start() for m in _WRAP_RE.finditer(text)]
    if not wraps:
        return text
    end = wraps[1] if len(wraps) > 1 else len(text)
    return text[wraps[0]:end]


def telegram_media_urls(url, session=None, timeout=(8, 20), max_items=30):
    """Ordered media URLs of a public Telegram post, or []."""
    if not is_telegram_post_url(url):
        return []
    try:
        resp = (session or requests.Session()).get(
            _preview_url(url), headers={"User-Agent": _UA, "Accept-Language": "en"},
            timeout=timeout, allow_redirects=True)
        text = resp.text or ""
        if resp.status_code >= 400:
            return []
    except Exception as e:
        log.info("Telegram preview fetch failed (%s)", type(e).__name__)
        return []
    scope = _first_message_slice(text)
    found = []
    for pattern in _PHOTO_RES + _VIDEO_RES:
        for match in pattern.finditer(scope):
            found.append((match.start(), _html.unescape(match.group(1))))
    if not found:
        og = _OG_IMAGE_RE.search(text)
        if og:
            found.append((0, _html.unescape(og.group(1))))
    found.sort()
    out, seen = [], set()
    for _, media_url in found:
        if not media_url.startswith(("http://", "https://")) or media_url in seen:
            continue
        seen.add(media_url)
        out.append(media_url)
        if len(out) >= max_items:
            break
    return out
