"""Extend yt-dlp's authenticated Instagram extraction to retain photo slides.

Upstream intentionally exposes only videos. Reuse its login/API handling rather
than scraping previews or substituting video thumbnails for actual media.

Story links (``/stories/<user>/<id>``) are detected here too: yt-dlp's
``InstagramStoryIE`` handles them, but they almost always require a logged-in
session, so the caller must map login failures to a clear message (cookies go
through ``YTDLP_COOKIE_FILE``). ``story_media_url`` is a bounded, anonymous
page-JSON fallback for the rare public case.
"""
import json
import logging
import re
from urllib.parse import urlparse

import requests

from yt_dlp.extractor.instagram import InstagramIE

log = logging.getLogger("musics.instagram_media")

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Direct media URLs inside the story page's embedded JSON.
_STORY_MEDIA_RE = re.compile(
    r'"(?:video_url|story_video_url|image_versions2[^"]*)"\s*:\s*\{[^{}]*'
    r'"url"\s*:\s*"(?P<url>https:[^"]+)"')
_STORY_VIDEO_RE = re.compile(r'"(?:video_url|story_video_url)"\s*:\s*"(?P<url>https:[^"]+)"')


def is_instagram_post(url):
    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    return (parsed.scheme in ('http', 'https')
            and (host == 'instagram.com' or host.endswith('.instagram.com'))
            and parsed.path.startswith(('/p/', '/reel/', '/reels/', '/tv/')))


def is_instagram_story(url):
    """``/stories/<username>/<id>`` (and /stories/highlights/<id>) links."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    return (parsed.scheme in ("http", "https")
            and (host == "instagram.com" or host.endswith(".instagram.com"))
            and parsed.path.startswith("/stories/"))


def _story_media_from_reels_block(text, url):
    """Media URL from the story page's preloaded reels_media JSON block.

    yt-dlp's story extractor currently fails even with valid cookies (its
    /api/v1/feed/reels_media/ endpoint 500s), while the story PAGE HTML
    already embeds the full media item — video_versions/image_versions2
    included (yt-dlp#17918). Returns the requested story's best media URL
    (video preferred, photo otherwise), or None.
    """
    idx = text.find("xdt_api__v1__feed__reels_media")
    if idx < 0:
        return None
    brace = text.find("{", idx)
    if brace < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[brace:])
    except Exception:
        return None
    items = [it for it in (obj.get("reels_media") or []) if isinstance(it, dict)]
    if not items:
        return None
    story_id = (url.rstrip("/").rsplit("/", 1) or [""])[-1]
    item = next((it for it in items if str(it.get("pk")) == story_id), items[0])
    videos = [v for v in (item.get("video_versions") or [])
              if isinstance(v, dict) and str(v.get("url") or "").startswith("https://")]
    if videos:
        videos.sort(key=lambda v: (v.get("width") or 0) * (v.get("height") or 0), reverse=True)
        return videos[0]["url"]
    candidates = [c for c in ((item.get("image_versions2") or {}).get("candidates") or [])
                  if isinstance(c, dict) and str(c.get("url") or "").startswith("https://")]
    if candidates:
        candidates.sort(key=lambda c: (c.get("width") or 0) * (c.get("height") or 0), reverse=True)
        return candidates[0]["url"]
    return None


def story_media_url(url, session=None, timeout=(6, 12)):
    """Best-effort direct media URL of a *public* story from its page JSON.

    Most stories need a login — then this returns None and the caller shows
    the dedicated "login required" message. Never raises; bounded by
    `timeout`.
    """
    sess = session or requests.Session()
    try:
        resp = sess.get(url, headers={"User-Agent": _UA, "Accept-Language": "en"},
                        timeout=timeout, allow_redirects=True)
        if resp.status_code >= 400 or "login" in str(resp.url).lower():
            return None
        text = resp.text
    except Exception as e:  # never raise out of the bot's worker threads
        log.info("Instagram story page fetch failed (%s)", type(e).__name__)
        return None
    parsed = _story_media_from_reels_block(text, url)
    if parsed:
        return parsed
    for pattern in (_STORY_VIDEO_RE, _STORY_MEDIA_RE):
        match = pattern.search(text)
        if match:
            video_url = match.group("url").replace("\\/", "/").replace("\\u0026", "&")
            if video_url.startswith("https://"):
                return video_url
    # Some pages embed the full URL as a plain JSON string value.
    for match in re.finditer(r'"(https://[^"]+\.mp4[^"]*)"', text):
        candidate = match.group(1).replace("\\/", "/")
        if "cdninstagram" in candidate or "fbcdn" in candidate:
            return candidate
    return None


class InstagramMediaIE(InstagramIE):
    def _extract_product_media(self, product_media):
        info = super()._extract_product_media(product_media)
        # Never turn a video with missing streams into a thumbnail download.
        if info.get('formats') or product_media.get('media_type') != 1:
            return info
        candidates = (product_media.get('image_versions2') or {}).get('candidates') or []
        images = [c for c in candidates if isinstance(c, dict)
                  and isinstance(c.get('url'), str) and c['url'].startswith('https://')]
        if not images:
            return info
        image = max(images, key=lambda c: (c.get('width') or 0) * (c.get('height') or 0))
        info['formats'] = [{
            'url': image['url'], 'ext': 'jpg', 'format_id': 'photo',
            'vcodec': 'jpeg', 'acodec': 'none',
            'width': image.get('width'), 'height': image.get('height'),
            'http_headers': {'Referer': 'https://www.instagram.com/'},
        }]
        return info
