"""Facebook media support.

Cobalt supports Facebook **videos only** — photo posts fail with
"No video formats found" from both cobalt and yt-dlp (whose Facebook
extractor only extracts videos). The reliable current approach for photo
posts is gallery-dl (the same tool production bots use), with
story.php/permalink.php links converted to the canonical /posts/<id> form.

This module:
  * detects Facebook *posts* (story.php / permalink.php / photo.php /
    /posts/ / <id>/posts/<pfbid>) vs reels/videos/watch links
  * converts story.php/permalink.php/photo.php URLs to the /posts/<id> form
  * downloads photos via gallery-dl (no dependencies beyond the CLI),
    returning media_item dicts exactly like the rest of the media pipeline
"""

import json
import logging
import os
import re
import subprocess
from urllib.parse import parse_qsl, urlparse, urlunparse

log = logging.getLogger("musics.facebook_media")

_FB_HOSTS = ("facebook.com", "www.facebook.com", "m.facebook.com", "mbasic.facebook.com",
             "fb.com", "www.fb.com")

_VIDEO_PATH_RE = re.compile(r"^/(?:reel|watch|videos|video|events)/", re.I)
_POST_PATH_RE = re.compile(r"^/(?:[^/]+/)?posts/(?P<post_id>[^/?#]+)", re.I)
_STORY_RE = re.compile(r"^/story\.php\b", re.I)
_PERMALINK_RE = re.compile(r"^/permalink\.php\b", re.I)
_PHOTO_RE = re.compile(r"^/photo\.php\b", re.I)


def is_facebook_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and (
        host in _FB_HOSTS or any(host.endswith("." + d) for d in _FB_HOSTS))


def is_facebook_video(url):
    """Reels/videos/watch/events: yt-dlp handles these; gallery-dl stays out."""
    if not is_facebook_url(url):
        return False
    path = urlparse(url).path or ""
    if _STORY_RE.match(path) or _PERMALINK_RE.match(path) or _PHOTO_RE.match(path):
        return False
    if _POST_PATH_RE.match(path):
        return False
    return bool(_VIDEO_PATH_RE.match(path))


def is_facebook_post(url):
    """Post-type URLs that should be handled by gallery-dl (not cobalt/yt-dlp)."""
    if not is_facebook_url(url):
        return False
    path = urlparse(url).path or ""
    if _STORY_RE.match(path) or _PERMALINK_RE.match(path) or _PHOTO_RE.match(path):
        return True
    return bool(_POST_PATH_RE.match(path))


def normalize_post_url(url):
    """story.php/permalink.php/photo.php -> /posts/<id> (stable form gallery-dl
    handles best). Anything already in a /posts/ form is returned unchanged."""
    if not is_facebook_post(url):
        return url
    parsed = urlparse(url)
    path = parsed.path or ""
    if _POST_PATH_RE.match(path):
        return url
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    post_id = (params.get("story_fbid") or params.get("story_id")
               or params.get("photo_id") or params.get("v")
               or params.get("id"))
    if not post_id:
        return url
    return urlunparse((parsed.scheme, parsed.netloc, f"/posts/{post_id}", "", "", ""))


class GalleryDlError(Exception):
    pass


def _gallery_dl_json(url, cookie_file=None, timeout=120):
    """Run gallery-dl with --dump-json; returns a list of result dicts."""
    cmd = ["gallery-dl", "-q", "--dump-json", "--restrict-filenames", "ascii+"]
    if cookie_file:
        cmd += ["-C", cookie_file]
    cmd.append(normalize_post_url(url))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise GalleryDlError("gallery-dl not installed") from e
    except subprocess.TimeoutExpired as e:
        raise GalleryDlError("gallery-dl timed out") from e
    out = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    if proc.returncode != 0 and not out:
        detail = (proc.stderr or proc.stdout or "gallery-dl failed").strip()[-400:]
        raise GalleryDlError(detail)
    return out


def download_facebook_photos(url, cookie_file=None, timeout=120, max_items=30):
    """Download photos from a Facebook post via gallery-dl.

    Returns a list of {"url", "name", "extension"} items — the caller fetches
    bytes with the usual bounded downloader. Raises GalleryDlError on failure.
    """
    target = normalize_post_url(url)
    results = _gallery_dl_json(target, cookie_file=cookie_file, timeout=timeout)
    items = []
    for entry in results:
        media_url = None
        for key in ("url", "src", "path", "image", "thumbnail"):
            candidate = entry.get(key)
            if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                media_url = candidate
                break
        if not media_url:
            continue
        filename = entry.get("filename") or entry.get("basename") or ""
        ext = os.path.splitext(filename)[1].lower().lstrip(".")
        items.append({"url": media_url, "name": os.path.basename(filename) if filename else "",
                      "extension": ext})
        if len(items) >= max_items:
            break
    if not items:
        raise GalleryDlError("gallery-dl returned no photos")
    return items
