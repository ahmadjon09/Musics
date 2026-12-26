"""Media-post extraction (X/Twitter, Instagram, Threads, generic links).

Returns a *manifest* of downloadable items for a post URL — photos,
videos, GIFs (as animations) and carousels (mixed media albums) — so the
Telegram bot can rebuild the post faithfully:

    {"title": ..., "items": [{"kind": "photo"|"video"|"animation"|"audio",
                              "ext": "jpg", "url": <direct>, ...}, ...]}

Why not just download everything here and hand bytes to the bot? The bot
runtime caps fetch responses at 30 MB and the bot may only upload one
post at a time; items are therefore served one by one via signed
/api/v1/media/<token> URLs (see http_api), each ≤29 MB (transcoded down
to fit when the source is larger).

Extraction layers, best-effort in order:
  1. yt-dlp (our attempt chain: player clients/PO/cookies/proxy) —
     handles X video tweets, Instagram posts/reels/carousels, Threads.
  2. X only: the public FxTwitter API (all media of a tweet: photos,
     video variants, animated GIFs) — yt-dlp's Twitter extractor refuses
     photo-only (and some GIF) posts.
  3. X only: status-page/oEmbed photo scan (legacy fallback, ported).
  4. Instagram/Threads only: embedded page-JSON direct-media scan.

Classification is the carousel fix: GIFs become "animation" (Telegram
sendAnimation), videos stay "video", images stay "photo" — previously
every carousel item was sent as a photo and GIFs simply failed.
"""

import logging
import os
import re
import secrets
import subprocess
import tempfile
import time
from urllib.parse import urlparse

import requests

from . import config, ytdlp_client
from .audio_dl import ram_tempdir

log = logging.getLogger(__name__)

# Stay under the tgcloud fetch() 30 MB response cap.
MAX_MEDIA_BYTES = 29 * 1024 * 1024
MAX_ITEMS = 10
_TOKEN_TTL = 3600

IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "avif"}
VIDEO_EXTS = {"mp4", "webm", "mov", "m4v", "mkv", "avi"}
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_X_HOSTS = ("x.com", "twitter.com")
_X_URL_RE = re.compile(r"^/(?:[\w-]+)/status/(?P<id>\d+)")
_FXTWITTER_API = "https://api.fxtwitter.com/status/{tweet_id}"


# --------------------------------------------------------------------- URLs

def _host(url):
    return (urlparse(url or "").hostname or "").lower()


def is_x_url(url):
    host = _host(url)
    if urlparse(url or "").scheme not in ("http", "https"):
        return False
    if not any(host == d or host.endswith("." + d) for d in _X_HOSTS):
        return False
    return bool(_X_URL_RE.match(urlparse(url).path or ""))


def tweet_id(url):
    m = _X_URL_RE.match(urlparse(url or "").path or "")
    return m.group("id") if m else None


def is_instagram_url(url):
    host = _host(url)
    return host == "instagram.com" or host.endswith(".instagram.com") or \
        host in ("threads.net", "threads.com") or host.endswith(".threads.net")


# --------------------------------------------------------------- token store

class MediaStore:
    """token -> manifest item (in-memory; bot re-asks on expiry)."""

    def __init__(self):
        self._items = {}

    def register(self, item):
        token = secrets.token_urlsafe(12)
        stored = dict(item)
        stored["_exp"] = int(time.time()) + _TOKEN_TTL
        self._items[token] = stored
        return token

    def get(self, token):
        item = self._items.get(token)
        if item is None:
            return None
        if item["_exp"] < time.time():
            del self._items[token]
            return None
        return item

    def prune(self):
        now = time.time()
        for token in [t for t, i in self._items.items() if i["_exp"] < now]:
            del self._items[token]


MEDIA_STORE = MediaStore()


# ------------------------------------------------------------- classification

def _ext_of(url, fallback=""):
    path = (urlparse(url or "").path or "").lower()
    name = path.rsplit("/", 1)[-1]
    if "." in name:
        ext = name.rsplit(".", 1)[-1].split("?")[0][:5]
        if ext.isalnum():
            return ext
    return fallback


IMAGE_CODECS = {"jpeg", "png", "mjpeg", "webp", "avif", "bmp", "tiff", "gif"}


def _is_video_format(fmt):
    vcodec = fmt.get("vcodec")
    if not vcodec or vcodec == "none":
        return False
    if vcodec.lower() in IMAGE_CODECS or (fmt.get("ext") or "").lower() in IMAGE_EXTS:
        return False
    note = f"{fmt.get('format_note') or ''} {fmt.get('format_id') or ''}".lower()
    if "storyboard" in note:
        return False
    if fmt.get("protocol") == "mhtml":
        return False
    return True


def _is_image_format(fmt):
    if fmt.get("vcodec") == "jpeg":
        return True
    ext = (fmt.get("ext") or "").lower()
    acodec = fmt.get("acodec")
    return ext in IMAGE_EXTS and acodec in (None, "none")


def _video_kind(fmt):
    ext = (fmt.get("ext") or "").lower()
    note = f"{fmt.get('format_id') or ''} {fmt.get('format_note') or ''}".lower()
    if ext == "gif" or "gif" in note or fmt.get("is_gif"):
        return "animation"
    return "video"


def _fmt_size(fmt):
    for key in ("filesize", "filesize_approx"):
        val = fmt.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    return 0


def pick_video_format(formats):
    """Best direct video format: highest quality within the fetch budget,
    else the best available (bytes layer transcodes it down to fit)."""
    videos = [f for f in formats or [] if _is_video_format(f) and f.get("url")]
    if not videos:
        return None

    def quality(f):
        return (f.get("height") or 0) * 1000 + (f.get("width") or 0) / 1000 \
            + (f.get("tbr") or 0) / 10

    within = [f for f in videos if 0 < _fmt_size(f) <= MAX_MEDIA_BYTES]
    if within:
        return max(within, key=quality)
    unknown = [f for f in videos if not _fmt_size(f)]
    if unknown:
        # Size unknown (HLS variants): prefer mp4 (direct) at ≤720p.
        mp4 = [f for f in unknown if (f.get("ext") or "") == "mp4"]
        pool = mp4 or unknown
        low = [f for f in pool if (f.get("height") or 0) <= 720]
        return max(low or pool, key=quality)
    return max(videos, key=quality)


def _item(kind, url, ext="", headers=None, width=0, height=0, duration=0,
          filesize=0, name=""):
    return {
        "kind": kind,
        "url": url,
        "ext": ext or _ext_of(url, "bin"),
        "http_headers": headers or {},
        "width": int(width or 0),
        "height": int(height or 0),
        "duration": int(duration or 0),
        "filesize": int(filesize or 0),
        "name": name or f"media.{ext or _ext_of(url, 'bin')}",
    }


def classify_entry(entry, out):
    """Append manifest items for one yt-dlp info dict (entry may itself be
    a carousel/playlist of entries)."""
    if not isinstance(entry, dict) or len(out) >= MAX_ITEMS:
        return
    entries = entry.get("entries")
    if entries:
        for sub in entries:
            classify_entry(sub, out)
            if len(out) >= MAX_ITEMS:
                return
        return
    formats = entry.get("formats") or []
    duration = entry.get("duration") or 0

    video = pick_video_format(formats)
    if video is not None:
        kind = _video_kind(video)
        if video.get("http_headers") and kind == "video":
            pass
        item = _item(
            kind, video.get("url"), ext=video.get("ext"),
            headers=video.get("http_headers") or {},
            width=video.get("width"), height=video.get("height"),
            duration=duration or video.get("duration"),
            filesize=_fmt_size(video),
            name=f"{kind}.{(video.get('ext') or 'mp4').lower()}",
        )
        item["needs_transcode"] = bool(
            item["filesize"] and item["filesize"] > MAX_MEDIA_BYTES)
        out.append(item)
        return

    images = [f for f in formats if _is_image_format(f) and f.get("url")]
    if images:
        best = max(images, key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))
        ext = (best.get("ext") or _ext_of(best.get("url"), "jpg")).lower()
        kind = "animation" if ext == "gif" else "photo"
        out.append(_item(
            kind, best.get("url"), ext=ext,
            headers=best.get("http_headers") or {},
            width=best.get("width"), height=best.get("height"),
            name=f"{kind}.{ext}",
        ))
        return

    audio = [f for f in formats
             if f.get("url") and (f.get("acodec") not in (None, "none"))
             and not _is_video_format(f)]
    if audio:
        best = max(audio, key=lambda f: f.get("abr") or 0)
        out.append(_item(
            "audio", best.get("url"), ext=best.get("ext") or "m4a",
            headers=best.get("http_headers") or {},
            duration=duration, filesize=_fmt_size(best), name="audio.m4a",
        ))
        return

    # No formats at all (e.g. photo-only post): largest thumbnail. For
    # video entries this is only reached when yt-dlp exposed nothing
    # playable — a poster photo beats an error.
    thumbs = [t for t in entry.get("thumbnails") or [] if t.get("url")]
    if thumbs:
        best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        ext = _ext_of(best.get("url"), "jpg")
        out.append(_item(
            "photo", best.get("url"), ext=ext,
            width=best.get("width"), height=best.get("height"),
            name=f"photo.{ext}",
        ))


# ------------------------------------------------------------------ FxTwitter

def parse_fxtwitter(data):
    """FxTwitter status JSON -> manifest items (photos/video/gif)."""
    items = []
    media = ((data or {}).get("tweet") or {}).get("media") or {}

    def from_variants(obj, kind):
        for variant in (obj or {}).get("variants") or []:
            if not isinstance(variant, dict):
                continue
            url = variant.get("url")
            if not url:
                continue
            ctype = (variant.get("content_type") or "").split(";")[0].strip()
            if ctype and ctype not in ("video/mp4", "video/webm"):
                continue
            if ".mp4" not in url and ".webm" not in url and ctype not in ("video/mp4", "video/webm"):
                continue
            ext = "webm" if ".webm" in url else "mp4"
            items.append(_item(
                kind, url, ext=ext,
                width=(obj or {}).get("width"), height=(obj or {}).get("height"),
                duration=(obj or {}).get("duration"),
                name=f"{kind}.{ext}",
            ))
            return  # first (best-listed) variant per media object

    for photo in media.get("photos") or []:
        if isinstance(photo, dict) and photo.get("url"):
            ext = _ext_of(photo["url"], "jpg")
            items.append(_item(
                "photo", photo["url"], ext=ext,
                width=photo.get("width"), height=photo.get("height"),
                name=f"photo.{ext}",
            ))
    vids = media.get("videos") or []
    if media.get("video"):
        vids = [media["video"]] + list(vids)
    for vid in vids:
        from_variants(vid, "video")
    from_variants(media.get("gif") or media.get("animated_gif"), "animation")
    return items[:MAX_ITEMS]


def fxtwitter_items(url, timeout=(6, 15)):
    tid = tweet_id(url)
    if not tid:
        return []
    try:
        resp = requests.get(
            _FXTWITTER_API.format(tweet_id=tid),
            headers={"User-Agent": "Mozilla/5.0 (compatible; KuyimBot/1.0)"},
            timeout=timeout)
        return parse_fxtwitter(resp.json())
    except Exception as e:
        log.info("fxtwitter failed (%s)", type(e).__name__)
        return []


_OEM_URL_RE = re.compile(r"https?://(?:pbs\.twimg\.com|video\.twimg\.com)/[^\s\"'<>]+")


def x_photo_items(url, max_images=MAX_ITEMS):
    """Photo-only X posts: scan the status page for twimg media URLs."""
    if "/status/" not in url:
        return []
    try:
        resp = requests.get(url, headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/json,*/*",
        }, timeout=(6, 20))
        html = resp.text
    except Exception as e:
        log.info("X status page fetch failed (%s)", type(e).__name__)
        return []
    seen, items = set(), []
    for m in _OEM_URL_RE.finditer(html):
        u = m.group(0)
        if u in seen or "profile" in u.lower() or "amplify_video_thumb" in u:
            continue
        seen.add(u)
        ext = _ext_of(u, "jpg")
        if ext in ("mp4", "webm"):
            items.append(_item("video", u, ext=ext, name=f"video.{ext}"))
        else:
            items.append(_item("photo", u, ext=ext or "jpg", name=f"photo.{ext or 'jpg'}"))
        if len(items) >= max_images:
            break
    return items


# --------------------------------------------------------- IG/Threads page scan

_PAGE_VIDEO_RE = re.compile(r'"(?:video_url|story_video_url)"\s*:\s*"(?P<url>https:[^"]+)"')
_PAGE_IMG_RE = re.compile(r'"url"\s*:\s*"(?P<url>https://[^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"')


def page_json_items(url, timeout=(6, 15)):
    """Best-effort direct media from an Instagram/Threads page's embedded
    JSON (public posts only; most need login cookies, which yt-dlp gets)."""
    try:
        resp = requests.get(url, headers={
            "User-Agent": BROWSER_UA, "Accept-Language": "en",
        }, timeout=timeout, allow_redirects=True)
        if resp.status_code >= 400 or "login" in str(resp.url).lower():
            return []
        text = resp.text
    except Exception as e:
        log.info("IG/Threads page scan failed (%s)", type(e).__name__)
        return []
    items, seen = [], set()
    for m in _PAGE_VIDEO_RE.finditer(text):
        u = m.group("url").replace("\\/", "/").replace("\\u0026", "&")
        if u not in seen:
            seen.add(u)
            items.append(_item("video", u, ext="mp4", name="video.mp4"))
    for m in _PAGE_IMG_RE.finditer(text):
        u = m.group("url").replace("\\/", "/").replace("\\u0026", "&")
        if u in seen or "profile" in u.lower():
            continue
        seen.add(u)
        items.append(_item("photo", u, ext=_ext_of(u, "jpg"), name=f"photo.{_ext_of(u, 'jpg')}"))
        if len(items) >= MAX_ITEMS:
            break
    return items[:MAX_ITEMS]


# ------------------------------------------------------------------ manifest

def _cookiefile():
    path = str(config.YTDLP_COOKIE_FILE or "")
    return path if path and os.path.isfile(path) else None


def extract_manifest(url, max_items=MAX_ITEMS):
    """{title, items[]} for a post URL. Raises ValueError when nothing
    usable could be extracted at any layer."""
    title = ""
    items = []

    def run(attempt):
        opts = {
            "socket_timeout": 10,
            "retries": 1,
            "noplaylist": False,
            "extract_flat": False,
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
        }
        cookiefile = _cookiefile()
        if cookiefile and not is_x_url(url):
            opts["cookiefile"] = cookiefile
        with ytdlp_client.open_ydl(url, opts, attempt) as ydl:
            return ydl.extract_info(url, download=False, process=False) or {}

    try:
        info = ytdlp_client.run_with_attempts(url, run)
        title = str(info.get("title") or "").strip()
        classify_entry(info, items)
        if not title:
            desc = str(info.get("description") or "").strip()
            title = desc.splitlines()[0][:200] if desc else ""
    except Exception as e:
        log.info("yt-dlp manifest failed (%s): %s", classify_error_name(e), e)

    if not items and is_x_url(url):
        items = fxtwitter_items(url)
    if not items and is_x_url(url):
        items = x_photo_items(url)
    if not items and is_instagram_url(url):
        items = page_json_items(url)
    items = items[:max_items]
    if not items:
        raise ValueError("no media could be extracted from this link")
    return {"title": title[:200], "items": items}


def classify_error_name(error):
    try:
        return ytdlp_client.classify_error(error)
    except Exception:
        return type(error).__name__


# ------------------------------------------------------------------- serving

def _http_headers(item):
    headers = {"User-Agent": BROWSER_UA}
    headers.update(item.get("http_headers") or {})
    return headers


def _download_capped(url, headers, cap):
    resp = requests.get(url, headers=headers, timeout=(10, 60), stream=True)
    resp.raise_for_status()
    chunks, total = [], 0
    for chunk in resp.iter_content(65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > cap:
            raise ValueError("media exceeds fetch budget")
        chunks.append(chunk)
    return b"".join(chunks)


def _ffmpeg_fit(src, item, out_path, headers=None):
    """Re-encode video/animation/audio (file path or URL) to fit the budget."""
    kind = item.get("kind")
    duration = int(item.get("duration") or 0)
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    if headers:
        header_arg = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        if header_arg:
            args += ["-headers", header_arg]
        if headers.get("User-Agent"):
            args += ["-user_agent", headers["User-Agent"]]
    args += ["-i", src]
    if kind == "audio":
        kbps = 128
        if duration:
            kbps = max(48, min(192, int(MAX_MEDIA_BYTES * 8 * 0.9 / duration / 1000)))
        args += ["-vn", "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out_path]
    else:
        if duration:
            total_bps = int(MAX_MEDIA_BYTES * 8 * 0.92 / duration)
            v_bps = max(250_000, total_bps - 96_000)
            args += [
                "-vf", "scale='min(1280,iw)':-2,fps=30",
                "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", str(v_bps), "-maxrate", str(v_bps), "-bufsize", str(v_bps * 2),
            ]
        else:
            args += [
                "-vf", "scale='min(854,iw)':-2,fps=30",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
            ]
        args += ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                 "-fs", str(MAX_MEDIA_BYTES), out_path]
    subprocess.run(args, check=True, timeout=600,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(out_path, "rb") as fh:
        return fh.read()


def _ffmpeg_fit_url(item, headers, out_path):
    """Transcode straight from the source URL (no giant download first)."""
    return _ffmpeg_fit(item["url"], item, out_path, headers)


def fetch_item_bytes(item):
    """(bytes, ext, name) for a manifest item, ≤ MAX_MEDIA_BYTES."""
    kind = item.get("kind") or "video"
    ext = (item.get("ext") or "bin").lower()
    headers = _http_headers(item)

    needs_fit = bool(item.get("needs_transcode")) or (
        item.get("filesize") and item["filesize"] > MAX_MEDIA_BYTES)
    if needs_fit and kind in ("video", "animation", "audio"):
        with tempfile.TemporaryDirectory(dir=ram_tempdir()) as tmp:
            out = os.path.join(tmp, "fit.mp4" if kind != "audio" else "fit.mp3")
            data = _ffmpeg_fit_url(item, headers, out)
            fit_ext = "mp3" if kind == "audio" else "mp4"
            return data, fit_ext, f"{kind}.{fit_ext}"

    try:
        data = _download_capped(item["url"], headers, MAX_MEDIA_BYTES)
    except ValueError:
        if kind == "photo":
            data = _shrink_image(item, headers)
            return data, "jpg", "photo.jpg"
        with tempfile.TemporaryDirectory(dir=ram_tempdir()) as tmp:
            src = os.path.join(tmp, f"src.{ext}")
            raw = requests.get(item["url"], headers=headers, timeout=(10, 120))
            raw.raise_for_status()
            with open(src, "wb") as fh:
                fh.write(raw.content)
            out = os.path.join(tmp, "fit.mp4")
            data = _ffmpeg_fit(src, item, out)
            fit_ext = "mp3" if kind == "audio" else "mp4"
            return data, fit_ext, f"{kind}.{fit_ext}"
    return data, ext, item.get("name") or f"{kind}.{ext}"


def _shrink_image(item, headers):
    """Downscale an oversized photo to JPEG under the budget (PIL)."""
    from PIL import Image
    import io

    raw = requests.get(item["url"], headers=headers, timeout=(10, 120))
    raw.raise_for_status()
    img = Image.open(io.BytesIO(raw.content)).convert("RGB")
    for quality, max_side in ((82, 2560), (70, 1920), (55, 1280)):
        cand = img.copy()
        cand.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        cand.save(buf, "JPEG", quality=quality)
        data = buf.getvalue()
        if len(data) <= MAX_MEDIA_BYTES:
            return data
    return data[:MAX_MEDIA_BYTES]
