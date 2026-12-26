"""gallery-dl backed fallback for image-centric platforms.

Cobalt covers Bluesky/Tumblr/Reddit video well, and yt-dlp covers most
video sites, but photo posts on several networks have no extractor at
all (Reddit galleries, Tumblr photo posts, Mastodon attachments, Imgur
albums). gallery-dl handles all of them anonymously. This module detects
those URLs (:func:`gallery_kind`) and runs gallery-dl for direct media
URLs (:func:`download_gallery_refs`) — the caller does the bounded
byte downloads through the usual pipeline. Facebook photos have their
own older helper in facebook_media.py; this one is the generic path.
"""

import json
import logging
import os
import re
import shutil
import subprocess
from urllib.parse import urlparse

log = logging.getLogger("musics.gallery_media")


def _gallery_dl_exe():
    """gallery-dl binary: PATH first, then the venv scripts dir (HF Spaces
    may not put the venv bin on PATH, where pip installs gallery-dl)."""
    found = shutil.which("gallery-dl")
    if found:
        return found
    try:
        import sysconfig
        candidate = os.path.join(sysconfig.get_path("scripts"), "gallery-dl")
    except Exception:
        return "gallery-dl"
    return candidate if os.path.isfile(candidate) else "gallery-dl"

_REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "np.reddit.com"}
_IMGUR_HOSTS = {"imgur.com", "www.imgur.com", "m.imgur.com"}
_MASTODON_PATH_RES = (
    re.compile(r"^/@[\w.-]+/\d+$"),
    re.compile(r"^/users/[\w.-]+/statuses/\d+$"),
)


class GalleryMediaError(Exception):
    """gallery-dl could not produce media refs for the URL."""


def _host_path(url):
    parsed = urlparse(url or "")
    return (parsed.hostname or "").lower(), parsed.path or ""


def gallery_kind(url):
    """Fallback kind for gallery-dl-backed platforms, or None.

    Deliberately narrow: single-post shapes only (never whole subreddits,
    profiles or feeds), so a pasted link downloads that post — nothing else.
    """
    host, path = _host_path(url)
    if not host:
        return None
    if host == "bsky.app" or host.endswith(".bsky.app"):
        return "bluesky" if "/post/" in path else None
    if host == "tumblr.com" or host.endswith(".tumblr.com"):
        if "/post/" in path or re.match(r"^/blog/view/[^/]+/\d+$", path):
            return "tumblr"
        return None
    if host in _REDDIT_HOSTS:
        return "reddit" if ("/comments/" in path or "/gallery/" in path) else None
    if host in _IMGUR_HOSTS:
        return "imgur" if (path.startswith(("/a/", "/gallery/"))) else None
    # Mastodon-compatible instances keep post URLs shaped /@user/<id> (or
    # /users/<user>/statuses/<id>) on their own host — pattern-matched here
    # instead of enumerating instances. This only ever runs after cobalt
    # and yt-dlp produced nothing, inside a hard time budget.
    if any(pattern.match(path) for pattern in _MASTODON_PATH_RES):
        return "mastodon"
    return None


def _gallery_dl_json(url, cookie_file=None, timeout=40):
    """Run gallery-dl with --dump-json; returns a list of result dicts."""
    cmd = [_gallery_dl_exe(), "-q", "--dump-json", "--restrict-filenames", "ascii+"]
    if cookie_file:
        cmd += ["-C", cookie_file]
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise GalleryMediaError("gallery-dl not installed") from e
    except subprocess.TimeoutExpired as e:
        raise GalleryMediaError("gallery-dl timed out") from e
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
        raise GalleryMediaError(detail)
    return out


def download_gallery_refs(url, cookie_file=None, timeout=40, max_items=30):
    """Direct media URLs of a post via gallery-dl: [{"url", "name"}].

    Raises GalleryMediaError on failure or when the post holds no media.
    """
    results = _gallery_dl_json(url, cookie_file=cookie_file, timeout=timeout)
    refs = []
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
        refs.append({"url": media_url, "name": filename.rsplit("/", 1)[-1]})
        if len(refs) >= max_items:
            break
    if not refs:
        raise GalleryMediaError("gallery-dl returned no media")
    return refs
