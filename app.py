"""Musics — Telegram music bot + Gradio UI, running on Hugging Face ZeroGPU.

* SoundCloud and YouTube music search and download (yt-dlp)
* Song identification from audio / voice messages / videos (ShazamIO)
* Video / photo / carousel downloads from links (self-hosted cobalt, yt-dlp fallback)
* GPU audio pre-processing for identification (`@spaces.GPU`, ZeroGPU)
* Persistent SQLite cache (`db.py`) — search results, identifications,
  Telegram file_ids and settings survive restarts/rebuilds
"""

# `spaces` must be imported before torch on ZeroGPU. Allow local/dev runs without it.
try:
    import spaces  # noqa: I001
except ImportError:
    import types as _types

    class _GPUMarker:
        def __call__(self, *args, **kwargs):
            def deco(fn):
                return fn
            return deco

        def __get__(self, obj, objtype=None):
            return self

    _spaces = _types.ModuleType("spaces")
    _spaces.GPU = _GPUMarker()
    spaces = _spaces

import asyncio
import contextvars
import functools
import glob
import hashlib
import hmac
import html
from http.cookiejar import MozillaCookieJar
from http.cookies import SimpleCookie, CookieError
import io
import logging
import os
import random
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, TimeoutError as PoolTimeoutError, wait
from contextlib import contextmanager
from urllib.parse import parse_qsl, quote_plus, urljoin, urlparse

from PIL import Image

import gradio as gr
import numpy as np
import requests
import telebot
import yt_dlp
from mutagen.id3 import APIC, ID3, TIT2, TPE1, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from shazamio import Shazam
from telebot import apihelper, types

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from db import open_store, migrate_legacy_json, read_legacy_json
from i18n import LANGS, set_lang, t, tracks_count
from youtube_egress import WarpManager
from instagram_media import (InstagramMediaIE, is_instagram_post, is_instagram_story,
                             story_media_url)
from x_media import (is_x_url, x_format, x_format_sort, x_media_entries,
                     x_media_variants, x_photo_urls, x_photo_urls_fx)
from facebook_media import (is_facebook_url, is_facebook_video, is_facebook_post,
                            download_facebook_photos, facebook_video_url, GalleryDlError)
from pinterest_media import is_pinterest_url, pinterest_media_url
from gallery_media import download_gallery_refs, gallery_kind
from threads_media import is_threads_url, threads_media_urls
from telegram_media import is_telegram_post_url, telegram_media_urls
from instagram_music import music_in_post, best_track_in_post
from ranking import rank_results, relevance_score, pin_exact_match
import status as _bot_status
from miniapp import build_miniapp_app, parse_admin_ids
from media_probe import probe_bytes as _probe_media_bytes, sniff_kind, start_rust_download
from circle_video import CircleError, make_circle, make_gif
from audio_effects import apply_effect
from sticker import make_sticker

try:
    import torch
except ImportError:  # local run without torch: identification still works
    torch = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("musics")

# ==========================================
# CONFIG
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
# Hugging Face Spaces block api.telegram.org, so the bot needs a proxy
# (e.g. a Cloudflare Worker) — see README. Example: https://tg.example.workers.dev
TELEGRAM_API_URL = os.getenv("TELEGRAM_API_URL", "").strip().rstrip("/")
# A ZeroGPU call has to wait for a GPU (often 1-5 s). The bot pre-processes audio
# on CPU by default (a few ms); the Gradio "Identify" tab uses the GPU.
BOT_USE_GPU = os.getenv("BOT_USE_GPU", "0") == "1"

# /data must be a mounted persistent volume on Hugging Face Spaces.
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_LEGACY_CACHE_FILE = os.path.join(_BASE_DIR, "cache.json")  # pre-SQLite JSON cache, migrated once


def _default_db_file():
    env = os.getenv("DB_FILE", "").strip() or os.getenv("CACHE_FILE", "").strip()
    if env:
        path = os.path.abspath(os.path.expanduser(env))
        if path.endswith(".json"):  # a legacy CACHE_FILE value -> sibling .db file
            path = path[:-len(".json")] + ".db"
        return path
    return "/data/musics/cache.db" if os.path.isdir("/data") else os.path.join(_BASE_DIR, "cache.db")


DB_FILE = _default_db_file()
# ALL persistent data lives in the single SQLite file above: on the Space
# it is /data/musics/cache.db — i.e. inside the HF Bucket
# hf://buckets/ahmadjon09/musik-bot mounted at /data — so it survives
# restarts/rebuilds. (Neon/Postgres was removed; there is no DB_URL anymore.)
CACHE_TTL = 24 * 60 * 60  # 24 hours

SAMPLE_RATE = 16000
RECOGNITION_WINDOW_SECONDS = 12
MAX_INPUT_SECONDS = 600
SEARCH_LIMIT = 30
SEARCH_CACHE_TTL = 30 * 60
SEARCH_WAIT_SECONDS = 10
# How long the parallel search may run before it is treated as failed, and how often
# the ephemeral search-phase draft is refreshed while waiting.
SEARCH_JOB_TIMEOUT_SECONDS = 60
DRAFT_REFRESH_SECONDS = 5
SC_SEARCH_PAGES = 3
UNAVAILABLE_TTL = 60 * 60
TRACKS_PER_PAGE = 10
MIN_TRACK_SECONDS = 50
MAX_TRACK_SECONDS = 20 * 60
MAX_YOUTUBE_MUSIC_SECONDS = 10 * 60
# Inline mode is strictly capped: longer audio is dropped from @bot results,
# because an inline upload must stay well under the 50 MB bot limit.
INLINE_MAX_SECONDS = 12 * 60
MAX_UPLOAD_BYTES = 49 * 1024 * 1024  # Telegram bots can send files up to 50 MB
MAX_GETFILE_BYTES = 20 * 1024 * 1024  # ...and download files up to 20 MB
# Uploads of up to 50 MB can take minutes; the default 30 s API read timeout
# used to abort them mid-transfer ("bot shows only the loading emoji").
UPLOAD_TIMEOUT = 180
# YouTube search: query music.youtube.com first (songs only), fall back to
# filtered web search. Set YOUTUBE_MUSIC_SEARCH=0 to disable.
YOUTUBE_MUSIC_SEARCH = os.getenv("YOUTUBE_MUSIC_SEARCH", "1").strip().lower() not in ("0", "false", "no")

# Media downloader: your own cobalt instance (https://github.com/imputnet/cobalt), e.g.
# https://cobalt.example.com/ — the public api.cobalt.tools does not allow other projects.
# Without it the bot falls back to yt-dlp.
COBALT_API_URL = os.getenv("COBALT_API_URL", "").strip()
COBALT_API_KEY = os.getenv("COBALT_API_KEY", "").strip()
YTDLP_COOKIE_FILE = os.getenv("YTDLP_COOKIE_FILE", "").strip()
# Optional bgutil PO-token provider for YouTube (see _pot_extractor_args):
# YTDLP_POT_PROVIDER_URL = HTTP provider base URL (http://host:4416);
# YTDLP_POT_SCRIPT_HOME = local bgutil-ytdlp-pot-provider server build dir.
YTDLP_POT_PROVIDER_URL = os.getenv("YTDLP_POT_PROVIDER_URL", "").strip()
YTDLP_POT_SCRIPT_HOME = os.getenv("YTDLP_POT_SCRIPT_HOME", "").strip()
GALLERY_DL_COOKIE_FILE = os.getenv("GALLERY_DL_COOKIE_FILE", "").strip()
SOUNDCLOUD_COOKIE = os.getenv("SOUNDCLOUD_COOKIE", "").strip()
YOUTUBE_SEARCH_ENABLED = os.getenv("YOUTUBE_SEARCH_ENABLED", "1").strip().lower() not in ("0", "false", "no")
YOUTUBE_PROXY = os.getenv("YOUTUBE_PROXY", "").strip()
if YOUTUBE_PROXY:
    try:
        parsed_proxy = urlparse(YOUTUBE_PROXY)
        if (parsed_proxy.scheme not in ("http", "https", "socks5", "socks5h") or
                not parsed_proxy.hostname or not parsed_proxy.port or parsed_proxy.path not in ("", "/") or
                parsed_proxy.query or parsed_proxy.fragment):
            raise ValueError("Invalid proxy")
    except ValueError:
        log.warning("Invalid YOUTUBE_PROXY; ignoring it")
        YOUTUBE_PROXY = ""
# Opting in explicitly accepts Cloudflare's WARP terms; see README.
WARP_ENABLED = os.getenv("WARP_ENABLED", "0").strip().lower() in ("1", "true", "yes")
WARP_MANAGER = WarpManager(enabled=WARP_ENABLED and not YOUTUBE_PROXY,
                           state_dir=os.getenv("WARP_STATE_DIR", "").strip() or None)
if COBALT_API_URL and not COBALT_API_URL.endswith("/"):
    COBALT_API_URL += "/"

# ==========================================
# PERSISTENT CACHE — SQLite on the HF Bucket (db.py)
# ==========================================
# One database holds every cached value (search results, Telegram file_ids,
# Shazam results, user language, the SoundCloud client_id). Single writer
# process, thread-safe store; on the Space the file lives in the mounted
# HF Bucket (/data) and survives restarts/rebuilds. See db.py.


# ---------- telemetry: status counters, log capture ----------

_bot_status.attach_log_capture()

# ADMIN_IDS (comma/space separated) gates the admin panel + maintenance control.
ADMIN_IDS = parse_admin_ids(os.getenv("ADMIN_IDS", ""))
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()

_maintenance = {"on": False}


def is_admin(user_id):
    try:
        return int(user_id) in ADMIN_IDS
    except (TypeError, ValueError):
        return False


def maintenance_enabled():
    return bool(_maintenance["on"])


def set_maintenance(on):
    _maintenance["on"] = bool(on)
    return _maintenance["on"]


def _cache_stats():
    return {"entries": store.count()}


def _user_count():
    """Best-effort count of chats the bot has served (sessions registry)."""
    with _sessions_lock:
        return len({cid for cid, _ in _sessions})


def _logs(n):
    return _bot_status.recent_logs(n)


store = open_store(DB_FILE)


def _read_cache(path):
    """Read the legacy JSON cache format ({key: {"v": ..., "t": ...}}); migration only."""
    return read_legacy_json(path)


# One-time migration of the old JSON cache into SQLite (only into an empty DB,
# so a restart never re-imports stale entries over fresh ones).
if store.count() == 0:
    for legacy in (os.getenv("CACHE_FILE", "").strip(), _LEGACY_CACHE_FILE):
        if legacy and legacy.endswith(".json") and os.path.exists(legacy):
            migrated = migrate_legacy_json(legacy, store)
            if migrated:
                log.info("📦 Migrated %d legacy JSON cache entries into SQLite", migrated)
            break
if DB_FILE.startswith("/data/"):
    log.info("📦 SQLite cache on HF Bucket mount at %s (%d entries)", DB_FILE, store.count())
elif DB_FILE == os.path.join(_BASE_DIR, "cache.db"):
    log.warning("Cache uses ephemeral app storage; mount the HF Bucket at /data "
                "(hf://buckets/ahmadjon09/musik-bot) or set DB_FILE to survive rebuilds")
else:
    log.info("📦 SQLite cache at %s (%d entries)", DB_FILE, store.count())


def cache_get(key, ttl=CACHE_TTL):
    """ttl=None -> the entry never expires (file_ids, language); otherwise the
    entry is valid while 0 <= now - created_at < ttl."""
    return store.get(key, ttl=ttl)


def cache_set_many(values):
    """Persist a batch in one transaction (one write per batch, not per item)."""
    store.set_many(values)


def cache_set(key, value):
    store.set_many({key: value})


def cache_size():
    return store.count()


# ---------- generic retry with backoff ----------

def with_retry(func, attempts=3, base_delay=0.5, retry_exceptions=(requests.RequestException,), log_ctx=""):
    """Run func() with exponential backoff on transient errors; re-raise the last
    error after the final attempt. Used for Telegram API calls and Shazam so a
    single read timeout never surfaces as an unhandled handler error."""
    delay = base_delay
    for attempt in range(1, max(1, attempts) + 1):
        try:
            return func()
        except retry_exceptions as e:
            if attempt >= max(1, attempts):
                raise
            log.info("%s failed (%s); retrying in %.1fs (%d/%d)",
                     log_ctx or getattr(func, "__name__", "call"), type(e).__name__, delay, attempt, attempts)
            time.sleep(delay)
            delay *= 2
    return None  # pragma: no cover - unreachable


# ==========================================
# SOUNDCLOUD — direct API, everything in RAM
# ==========================================
# Fast path: 1 API request for search, 1 for the stream URL, then all HLS
# segments are downloaded in parallel into memory and sent straight to
# Telegram from a BytesIO. yt-dlp is only used as a fallback.

SC_API = "https://api-v2.soundcloud.com"
http = requests.Session()
http.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Origin": "https://soundcloud.com",
    "Referer": "https://soundcloud.com/",
})
def soundcloud_cookies(raw):
    """Parse a browser Cookie header, without logging its sensitive contents."""
    raw = raw.strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()
    if not raw or "\n" in raw or "\r" in raw:
        return {}
    try:
        parsed = SimpleCookie()
        parsed.load(raw)
        return {name: morsel.value for name, morsel in parsed.items()}
    except CookieError:
        log.warning("Invalid SOUNDCLOUD_COOKIE; continuing without cookies")
        return {}


SC_COOKIES = soundcloud_cookies(SOUNDCLOUD_COOKIE)
for name, value in SC_COOKIES.items():
    # Cookies must not be sent to CDN hosts or other services.
    http.cookies.set(name, value, domain=".soundcloud.com", path="/", secure=True)


@contextmanager
def soundcloud_ytdlp_options(options):
    """Give yt-dlp a temporary Netscape cookie jar; never write secrets to the repo."""
    if not SC_COOKIES:
        yield options
        return
    with tempfile.TemporaryDirectory(prefix="sc-cookies-", dir="/dev/shm" if os.access("/dev/shm", os.W_OK) else None) as d:
        path = os.path.join(d, "cookies.txt")
        jar = MozillaCookieJar(path)
        for cookie in http.cookies:
            if cookie.domain == ".soundcloud.com":
                jar.set_cookie(cookie)
        jar.save(ignore_discard=True, ignore_expires=True)
        os.chmod(path, 0o600)
        yield {**options, "cookiefile": path}


def is_soundcloud_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and (host == "soundcloud.com" or host.endswith(".soundcloud.com"))


def is_youtube_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    domains = ("youtube.com", "youtu.be", "youtube-nocookie.com")
    return parsed.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in domains)


def youtube_proxy():
    """Use an explicitly configured proxy, or a verified loopback WARP proxy."""
    return YOUTUBE_PROXY or WARP_MANAGER.proxy_url()


def youtube_egress_scope():
    # Do not write a proxy address or its credentials into the persistent cache.
    proxy = youtube_proxy()
    return "proxy-" + hashlib.sha256(proxy.encode()).hexdigest()[:16] if proxy else "direct"


class _QuietYtDlpLogger:
    # yt-dlp may include proxy URLs in diagnostics. Do not emit them to Space logs.
    def debug(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


_YTDLP_PROXY_LOGGER = _QuietYtDlpLogger()


def _with_youtube_proxy(url, attempt):
    """Try one route for extraction and transfer; retry direct on failure."""
    proxy = youtube_proxy() if is_youtube_url(url) else None
    if not proxy:
        return attempt(None)
    try:
        return attempt(proxy)
    except Exception as error:
        # A real DRM stream cannot be decrypted by either route; do not retry
        # known size limits or other specific media errors, only missing files.
        if isinstance(error, MediaError) and error.key not in ("err_download", "err_audio"):
            raise
        if _availability_reason(error) == "drm":
            raise yt_dlp.utils.DownloadError("DRM protected") from None
        if "larger than 50 MB" in str(error):
            raise RuntimeError("File is larger than 50 MB") from None
        proxy_reason = _availability_reason(error)
        log.info("YouTube proxy attempt unavailable (%s); trying direct", type(error).__name__)
    # Run outside the except block so a direct error's traceback never includes
    # a proxy exception, which could contain a credential-bearing proxy URL.
    try:
        # Empty proxy overrides ambient proxy variables for this retry only.
        return attempt("")
    except Exception as direct_error:
        # Don't mark the video unavailable when only one route reported an
        # availability restriction and the other failed for a network reason.
        if not proxy_reason and _availability_reason(direct_error):
            raise RuntimeError("YouTube proxy attempt failed") from None
        raise


def _pot_extractor_args():
    """PO-token (POT) provider wiring for YouTube (bgutil yt-dlp plugin).

    YouTube increasingly answers datacenter-IP extraction with GVS PO-token
    checks (403 / "Sign in to confirm you're not a bot"). The bgutil plugin
    (in requirements.txt) mints tokens via a provider server. This helper
    only activates when the operator configured one — nothing changes
    otherwise, and the WARP egress + cookies + EJS JS solver remain the
    primary defence. The mweb-first player_client list is what actually
    triggers the GVS token flow (the default visionos/web clients fail with
    LOGIN_REQUIRED before a token is ever requested). Env is read per call
    so tests/operators can toggle it without a restart of the import.
    """
    provider_url = os.getenv("YTDLP_POT_PROVIDER_URL", "").strip()
    script_home = os.getenv("YTDLP_POT_SCRIPT_HOME", "").strip()
    if not provider_url and not script_home:
        return {}
    args = {"youtube": {"player_client": ["mweb", "tv", "web_safari"]}}
    if provider_url:
        args["youtubepot-bgutilhttp"] = {"base_url": provider_url}
    if script_home:
        args["youtubepot-bgutilscript"] = {"server_home": script_home}
    return args


def _apply_pot_options(url, options):
    """Merge PO-token extractor args into yt-dlp options (YouTube only)."""
    if not is_youtube_url(url):
        return options
    pot = _pot_extractor_args()
    if not pot:
        return options
    merged = {**(options.get("extractor_args") or {}), **pot}
    return {**options, "extractor_args": merged}


def _runtime_exe(name):
    """Absolute path of an external executable (deno/node/ffmpeg), or None.

    shutil.which covers PATH; the venv scripts dir covers hosts (HF Spaces)
    where the venv bin directory is not on PATH — pip-installed runtimes
    (the `deno` PyPI package, ffmpeg) land there, and yt-dlp only finds them
    via PATH otherwise.
    """
    found = shutil.which(name)
    if found:
        return found
    try:
        import sysconfig
        candidate = os.path.join(sysconfig.get_path("scripts"), name)
    except Exception:
        return None
    return candidate if os.path.isfile(candidate) and os.access(candidate, os.X_OK) else None


def _js_runtimes():
    """yt-dlp JS runtimes for challenge solving (YouTube, VK, ...).

    Deno (the pip `deno` package — enabled by yt-dlp by default) is the
    reliable runtime; node is the backup when a real binary exists. Only
    runtimes whose binary actually exists are passed: a missing node must
    never disable challenge solving altogether (the old hardcoded
    {"node": {}} silently broke every JS-challenged platform whenever the
    nodejs-wheel shim could not provide node).
    """
    runtimes = {}
    for name in ("deno", "node"):
        path = _runtime_exe(name)
        if path:
            runtimes[name] = {"path": path}
    return runtimes


def _ffmpeg_exe():
    """ffmpeg binary for yt-dlp merges/postprocessing, or None (PATH lookup)."""
    return _runtime_exe("ffmpeg")


try:
    # One-line engine inventory at startup: a platform outage is usually a
    # missing runtime/ffmpeg/cobalt on the host, and this lands in Space logs.
    log.info("media engines: yt-dlp %s | deno=%s node=%s ffmpeg=%s gallery-dl=%s | cobalt=%s",
             getattr(yt_dlp.version, "__version__", "?"),
             _runtime_exe("deno") or "MISSING", _runtime_exe("node") or "MISSING",
             _runtime_exe("ffmpeg") or "MISSING", _runtime_exe("gallery-dl") or "MISSING",
             "configured" if COBALT_API_URL else "NOT configured (yt-dlp only)")
except Exception:
    pass


@contextmanager
def ytdlp_options_for_url(url, options, guest=False):
    options = _apply_pot_options(url, options)
    """Keep SoundCloud's OAuth cookie scoped to SoundCloud; use the general jar elsewhere."""
    if guest:
        yield options
    elif is_soundcloud_url(url) and SC_COOKIES:
        with soundcloud_ytdlp_options(options) as sc_opts:
            yield sc_opts
    elif YTDLP_COOKIE_FILE:
        # yt-dlp saves its cookie jar on exit. Use a private copy to avoid modifying
        # the configured secret or racing another download. Hosting platforms often
        # expose secrets as values, so accept either a path or the Netscape jar itself.
        base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
        with tempfile.TemporaryDirectory(prefix="ytdlp-cookies-", dir=base) as d:
            path = os.path.join(d, "cookies.txt")
            try:
                if any(c in YTDLP_COOKIE_FILE for c in "\r\n\t"):
                    with open(path, "w", encoding="utf-8") as f:
                        if not YTDLP_COOKIE_FILE.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
                            f.write("# Netscape HTTP Cookie File\n")
                        f.write(YTDLP_COOKIE_FILE)
                        if not YTDLP_COOKIE_FILE.endswith(("\r", "\n")):
                            f.write("\n")
                else:
                    shutil.copyfile(YTDLP_COOKIE_FILE, path)
                os.chmod(path, 0o600)
            except (OSError, ValueError):
                # Never include the configured value: an inline secret must not leak
                # through a filename error or become the context of a later exception.
                log.warning("YTDLP_COOKIE_FILE unavailable; continuing without cookies")
                cookie_opts = options
            else:
                cookie_opts = {**options, "cookiefile": path}
            # Yield outside except/else so a cookie setup error cannot appear in the
            # traceback of an unrelated yt-dlp failure inside the caller.
            yield cookie_opts
    else:
        yield options


http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=64, max_retries=2))
sc_guest_http = requests.Session()
sc_guest_http.headers.update(http.headers)
sc_guest_http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=2))
SEGMENT_POOL = ThreadPoolExecutor(max_workers=24, thread_name_prefix="segment")
SIDE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="side")
SEARCH_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="search")

_client_id = None
_client_id_lock = threading.Lock()


def sc_client_id(refresh=False):
    """SoundCloud web client_id, scraped from the site JS (same method as yt-dlp)."""
    global _client_id
    with _client_id_lock:
        if _client_id and not refresh:
            return _client_id
        if not refresh and (cached := cache_get("sc_client_id", ttl=None)):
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
                cache_set("sc_client_id", _client_id)
                return _client_id
        raise RuntimeError("Could not get a SoundCloud client_id")


def sc_get(url, *, _guest=False, **params):
    parsed_url = urlparse(url)
    host = (parsed_url.hostname or "").lower()
    token = (SC_COOKIES.get("oauth_token") if not _guest and parsed_url.scheme == "https"
             and host == "api-v2.soundcloud.com" else None)
    # Retry a rejected login anonymously, then refresh an expired client_id.
    for refresh in (False, True):
        params["client_id"] = sc_client_id(refresh=refresh)
        for authenticated in ((True, False) if token else (False,)):
            headers = {"Authorization": f"OAuth {token}"} if authenticated else {}
            session = sc_guest_http if _guest or (token and not authenticated) else http
            r = session.get(url, params=params, headers=headers, timeout=15)
            if r.status_code not in (401, 403):
                r.raise_for_status()
                return r.json()
        if refresh:
            r.raise_for_status()
    return r.json()


def format_duration(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def strip_emojis(text):
    """Clean external text while retaining musical version descriptors such as slowed."""
    text = "" if text is None else str(text)
    # Keep the keycap alternative first so its number/#/* base is removed too.
    text = re.sub(
        r"[0-9#*]\uFE0F?\u20E3"
        r"|[\U0001F000-\U0001FAFF\U000E0000-\U000E007F]"
        r"|[\u00A9\u00AE\u203C\u2049\u2122\u2139\u2194-\u2199\u21A9\u21AA"
        r"\u231A\u231B\u2328\u23CF\u23E9-\u23F3\u23F8-\u23FA\u24C2"
        r"\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE\u2600-\u27BF"
        r"\u2934\u2935\u2B05-\u2B07\u2B1B\u2B1C\u2B50\u2B55"
        r"\u3030\u303D\u3297\u3299]",
        "", text)
    # Remove joiners/selectors left after a multi-person or multiracial emoji.
    text = re.sub(r"[\u200D\u20E3\uFE0E\uFE0F]", "", text)
    # Remove promotional bracket notes, but retain musical version descriptors as text.
    version_descriptor = re.compile(
        r"(?i)\b(?:slowed|reverb|sped\s+up|speed\s+up|nightcore|remix|live|acoustic|"
        r"unplugged|cover|instrumental|karaoke|remaster(?:ed)?|extended|edit|mix|demo|"
        r"deluxe|mono|stereo|8d|bass\s+boosted)\b")

    def clean_parenthetical(match):
        content = match.group(1).strip()
        return f" {content} " if content and version_descriptor.search(content) else ""

    while "(" in text and ")" in text:
        cleaned = re.sub(r"[ \t]*\(([^()]*)\)", clean_parenthetical, text)
        if cleaned == text:
            break
        text = cleaned
    text = text.replace("—", "-")
    return re.sub(r"[ \t]+", " ", text).strip()


def split_artist_title(raw_title, uploader, artists=None):
    """'Artist - Song' -> ('Artist', 'Song'); falls back to the uploader name."""
    title = strip_emojis(raw_title) or "Unknown title"
    artist = ", ".join(filter(None, (strip_emojis(a) for a in artists))) if artists else ""
    uploader = strip_emojis(uploader)
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", title)
    if m:
        if not artist:
            return m.group(1), m.group(2)
        if m.group(1).lower() == artist.lower():
            return artist, m.group(2)
    return artist or uploader or "Unknown artist", title


def _is_usable(t):
    """Only full, unencrypted formats that can be handled by us or yt-dlp."""
    proto = (t.get("protocol") or "").lower()
    url = (t.get("url") or "").lower().split("?", 1)[0]
    preset = (t.get("preset") or "").lower()
    return bool(url) and not (
        t.get("snipped") or proto.startswith(("ctr-", "cbc-")) or "encrypted" in proto
        or "/encrypted-hls" in url or "/preview/" in url
        or re.search(r"/(?:preview|playlist)/0/30/", url) or preset.startswith("abr")
    )


def _is_opus(t):
    return (t.get("preset") or "").lower().startswith("opus") or "opus" in (t.get("mime") or "").lower()


def pick_transcoding(transcodings):
    """Prefer MP3, then AAC; let yt-dlp handle otherwise usable Opus streams."""
    def rank(t):
        mp3 = "mpeg" in t["mime"].lower() or t["preset"].lower().startswith("mp3")
        progressive = t["protocol"].lower() == "progressive"
        return (0 if mp3 else 2 if _is_opus(t) else 1,
                0 if progressive else 1, 0 if "160" in t["preset"] else 1)
    usable = sorted((t for t in transcodings if _is_usable(t)), key=rank)
    return usable[0] if usable else None


def track_from_api(item):
    user = item.get("user") or {}
    publisher_artist = (item.get("publisher_metadata") or {}).get("artist")
    artist, title = split_artist_title(item.get("title"), user.get("username"),
                                       [publisher_artist] if publisher_artist else None)
    art = item.get("artwork_url") or user.get("avatar_url")
    transcodings = [
        {
            "url": t["url"],
            "preset": t.get("preset") or "",
            "protocol": (t.get("format") or {}).get("protocol") or "",
            "mime": (t.get("format") or {}).get("mime_type") or "",
            "snipped": bool(t.get("snipped")),
        }
        for t in (item.get("media") or {}).get("transcodings") or [] if t.get("url")
    ]
    return {
        "id": str(item.get("id") or ""),
        "soundcloud_id": str(item.get("id") or ""),
        "source": "soundcloud",
        "name": strip_emojis(item.get("title")) or "Unknown title",
        "title": title,
        "artist": artist,
        "duration": int((item.get("full_duration") or item.get("duration") or 0) / 1000),
        "cover": re.sub(r"-[0-9a-z]+\.(jpg|png)$", r"-t500x500.\1", art) if art else None,
        "url": item.get("permalink_url"),
        "auth": item.get("track_authorization"),
        "policy": (item.get("policy") or "").upper(),
        "has_original": bool(item.get("downloadable") and item.get("has_downloads_left")),
        "transcodings": transcodings,
    }


class ProtectedTrackError(Exception):
    """No accessible full, unencrypted version of this track was found."""


def soundcloud_cookie_scope():
    if SC_COOKIES:
        return hashlib.sha256(SOUNDCLOUD_COOKIE.encode()).hexdigest()[:16]
    return "jar-" + youtube_cookie_scope() if YTDLP_COOKIE_FILE else "guest"


def youtube_cookie_scope():
    if not YTDLP_COOKIE_FILE:
        return "guest"
    if any(c in YTDLP_COOKIE_FILE for c in "\r\n\t"):
        # Hash the secret itself; never try to stat it as a filename.
        identity = "inline:" + YTDLP_COOKIE_FILE
    else:
        try:
            stat = os.stat(YTDLP_COOKIE_FILE)
            identity = f"{YTDLP_COOKIE_FILE}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"
        except (OSError, ValueError):
            identity = f"{YTDLP_COOKIE_FILE}:missing"
    return hashlib.sha256(identity.encode()).hexdigest()[:16]


def unavailable_key(track):
    source = track.get("source", "soundcloud")
    scope = (f"{youtube_cookie_scope()}:{youtube_egress_scope()}" if source == "youtube" else
             "guest" if track.get("auth_mode") == "guest" else soundcloud_cookie_scope())
    url_hash = hashlib.sha256((track.get("url") or "").encode()).hexdigest()[:24]
    # v8 invalidates older markers created for retryable format-selection errors.
    return f"unavailable8:{source}:{scope}:{url_hash}"


def mark_protected(track):
    cache_set(unavailable_key(track), True)


def is_downloadable(track):
    if not track.get("url") or not MIN_TRACK_SECONDS <= track.get("duration", 0) <= MAX_TRACK_SECONDS:
        return False
    if cache_get(unavailable_key(track), ttl=UNAVAILABLE_TTL):
        return False
    if track.get("source") == "youtube":
        # Flat search metadata cannot prove that a video will play; extraction checks later.
        return is_music_video(track.get("name") or track.get("title") or "", track.get("duration", 0))
    if track.get("has_original"):
        return True
    if track.get("policy") == "SNIP":
        return False
    return bool(pick_transcoding(track.get("transcodings") or []))


def _tracks_from_collection(collection, guest=False):
    tracks = [track_from_api(i) for i in collection or []
              if isinstance(i, dict) and i.get("id") and i.get("permalink_url")]
    if guest:
        for track in tracks:
            track["auth_mode"] = "guest"
            track["id"] = "sg_" + track["soundcloud_id"]
    # A BLOCK policy alone is not enough to reject an actually offered full stream/original.
    return [t for t in tracks if is_downloadable(t)]


def _soundcloud_next_params(next_href, query, page_size):
    """Follow only SoundCloud search pagination; never send OAuth to a supplied host."""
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
    """Fetch at most three pages to replace previews and protected search hits."""
    page_size = min(200, max(50, limit * 5))
    params = {"q": query, "limit": page_size, "offset": 0, "linked_partitioning": 1, "app_locale": "en"}
    tracks, seen, seen_pages = [], set(), set()
    for _ in range(SC_SEARCH_PAGES):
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
        params = _soundcloud_next_params(next_href, query, page_size) if next_href else None
        if not collection or not params:
            break
    return tracks


def _search_api(query, limit, guest=False):
    return _search_pages(query, limit, lambda params: sc_get(f"{SC_API}/search/tracks", _guest=guest, **params),
                         guest=guest)


def _search_ytdlp(query, limit):
    """Fallback: same paginated API, using yt-dlp's client_id and login handling."""
    with ytdlp_options_for_url("https://soundcloud.com/", {"quiet": True, "no_warnings": True}) as opts:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ie = ydl.get_info_extractor("SoundcloudSearch")
            ie.initialize()
            return _search_pages(query, limit, lambda params: ie._call_api(
                f"{SC_API}/search/tracks", query, query=params, headers=getattr(ie, "_HEADERS", {})))


def search_soundcloud(query, limit=SEARCH_LIMIT):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    key = f"search7:{soundcloud_cookie_scope()}:{limit}:{query.lower()}"
    cached = cache_get(key, ttl=SEARCH_CACHE_TTL)
    if cached is not None:
        available = [track for track in cached if is_downloadable(track)]
        if len(available) == len(cached):
            return remember_tracks(available[:limit])
    try:
        tracks = _search_api(query, limit)
    except Exception as e:
        log.warning("SoundCloud API search failed (%s), falling back to yt-dlp", type(e).__name__)
        tracks = _search_ytdlp(query, limit)
    if SC_COOKIES.get("oauth_token") and len(tracks) < limit:
        try:
            guest_tracks = _search_api(query, limit, guest=True)
            seen = {track.get("soundcloud_id", track["id"]) for track in tracks}
            for track in guest_tracks:
                sc_id = track.get("soundcloud_id", track["id"])
                if sc_id not in seen:
                    tracks.append(track)
                    seen.add(sc_id)
                    if len(tracks) >= limit:
                        break
        except Exception as e:
            log.info("Guest SoundCloud search unavailable (%s)", type(e).__name__)
    cache_set(key, tracks)
    return remember_tracks(tracks)


# Non-music content that must never appear in music search results:
# tutorials/lectures/podcasts/vlogs/interviews in uz/ru/en, plus shorts, pranks,
# reactions, news, documentaries, gameplay, audiobooks, full movies, episodes...
NON_MUSIC_RE = re.compile(
    r"(?i)(?<!\w)(?:tutorials?|lessons?|lectures?|podcasts?|interviews?|vlogs?|"
    r"webinars?|courses?|dars(?:lar|lik)?|saboq|maruza|ma['’]?ruza|"
    r"урок\w*|лекци\w*|подкаст\w*|интервью|обучени\w*|"
    r"shorts?|prank|reaction|news|новост\w*|документал\w*|documentar\w*|"
    r"gameplay|let'?s\s*play|walkthrough|unboxing|review|обзор\w*|разбор|"
    r"прохождение|мультфильм|multfilm|full\s+movie|полнометраж\w*|audiobook|"
    r"аудиокниг\w*|asmr|episode|выпуск\s*\d+|серия|seriya)(?!\w)")

# Strong evidence that a YouTube entry is an official music release.
MUSIC_HINT_RE = re.compile(
    r"(?i)(official\s+(?:music\s+)?video|official\s+audio|music\s+video|"
    r"lyric(?:s)?\s+video|lyrics?|\(audio\)|\[audio\]|audio\s+only)")


def is_music_video(title, duration):
    """Search-only filter: keep audio-length tracks and drop non-music videos.
    Direct video links are not restricted by this."""
    if not MIN_TRACK_SECONDS <= duration <= MAX_YOUTUBE_MUSIC_SECONDS:
        return False
    title = strip_emojis(title)
    if not title or len(title) > 140:
        return False
    # Emoji are stripped from the displayed title, not a reason to hide a song.
    return not NON_MUSIC_RE.search(title)


def music_score(entry, raw_title):
    """Rank YouTube entries so official music releases surface first.

    Topic/VEVO auto-generated channels (+3), official-audio/video/lyrics titles
    (+2), music metadata such as album/artists (+1) or the Music category (+1).
    Shorts URLs are pushed down (-2). Used for a stable sort, so equal scores
    keep the provider's original relevance order.
    """
    channel = (entry.get("channel") or entry.get("uploader") or "")
    channel_l = channel.lower()
    score = 0
    if channel_l.endswith("- topic") or "vevo" in channel_l:
        score += 3
    if MUSIC_HINT_RE.search(raw_title or ""):
        score += 2
    if entry.get("album") or entry.get("artists"):
        score += 1
    categories = entry.get("categories") or []
    if any(str(c).lower() == "music" for c in categories if c is not None):
        score += 1
    if "shorts" in str(entry.get("original_url") or entry.get("url") or ""):
        score -= 2
    return score


def inline_eligible(track):
    """Strict inline-mode filter: only downloadable tracks within the inline
    length cap (default 12 min) may appear in @bot inline results."""
    return (MIN_TRACK_SECONDS <= track.get("duration", 0) <= INLINE_MAX_SECONDS
            and is_downloadable(track))


def youtube_track_from_entry(entry):
    """Convert flat YouTube search metadata into a separately labelled track."""
    if not isinstance(entry, dict):
        return None
    video_id = str(entry.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return None
    try:
        duration = int(entry.get("duration") or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 < duration <= MAX_TRACK_SECONDS or entry.get("is_live") or entry.get("live_status") in ("is_live", "is_upcoming"):
        return None
    if entry.get("availability") in ("private", "premium_only", "subscriber_only"):
        return None
    raw_entry_title = entry.get("track") or entry.get("title") or ""
    raw_title = strip_emojis(raw_entry_title)
    if not is_music_video(raw_title, duration):
        return None
    artist = entry.get("artist")
    artists = [artist] if artist else entry.get("artists") or None
    if isinstance(artists, str):
        artists = [artists]
    uploader = (entry.get("channel") or entry.get("uploader") or "YouTube").removesuffix(" - Topic")
    artist, title = split_artist_title(raw_title, uploader, artists)
    return {
        "id": "yt_" + video_id, "source": "youtube", "name": raw_title,
        "title": title, "artist": artist, "duration": duration,
        "cover": entry.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "music_score": music_score(entry, raw_entry_title),
    }


def _youtube_options():
    return {"quiet": True, "no_warnings": True, "skip_download": True,
            "socket_timeout": 8, "retries": 1, "extractor_retries": 1, "js_runtimes": _js_runtimes()}


def _search_youtube(query, limit):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    key = f"ytsearch6:{youtube_cookie_scope()}:{youtube_egress_scope()}:{limit}:{query.lower()}"
    cached = cache_get(key, ttl=SEARCH_CACHE_TTL)
    if cached is not None:
        return [track for track in cached if is_downloadable(track)][:limit]
    url = "https://www.youtube.com/"
    # Keep a small buffer for non-music/filtered entries without fetching 2x pages.
    search_size = min(50, limit + 5)

    def search_once(proxy):
        # Search responses already contain flat video metadata. Do not resolve each
        # entry into a second YouTube request; a search has provider/proxy fallbacks,
        # so spending another extractor retry here only delays usable results.
        opts = {**_youtube_options(), "extract_flat": "in_playlist", "playlistend": search_size,
                "retries": 0, "extractor_retries": 0}
        if proxy is not None:
            opts.update({"proxy": proxy, "socket_timeout": 4})
            if proxy:
                opts["logger"] = _YTDLP_PROXY_LOGGER
        # YouTube Music search first (songs only), plain web search as fallback;
        # both go through the same non-music keyword + duration filter — and are
        # now issued IN PARALLEL so a slow music.youtube.com never delays the
        # plain search (and vice versa): each query gets its own YoutubeDL,
        # because yt-dlp instances are not thread-safe.
        queries = []
        if YOUTUBE_MUSIC_SEARCH:
            queries.append(f"https://music.youtube.com/search?q={quote_plus(query)}")
        queries.append(f"ytsearch{search_size}:{query}")

        def run_query(search_url):
            """One query → (tracks, error). Runs on its own thread/YoutubeDL."""
            found, last_error = [], None
            with ytdlp_options_for_url(url, dict(opts)) as options:
                with yt_dlp.YoutubeDL(options) as ydl:
                    try:
                        info = ydl.extract_info(search_url, download=False, process=False) or {}
                    except Exception as e:
                        log.info("YouTube search source failed (%s)", type(e).__name__)
                        return None, e
                    entries = info.get("entries") or ()
                    try:
                        for entry in entries:
                            track = youtube_track_from_entry(entry)
                            if track and is_downloadable(track):
                                found.append(track)
                                if len(found) >= limit:
                                    break
                    finally:
                        # A lazy search generator may otherwise fetch continuation pages
                        # after enough usable results have already been found.
                        close = getattr(entries, "close", None)
                        if close:
                            close()
            return found, last_error

        if len(queries) == 1:
            results = [run_query(queries[0])]
        else:
            with ThreadPoolExecutor(max_workers=len(queries), thread_name_prefix="ytq") as pool:
                # A fresh pool (not SEARCH_POOL): this code already runs inside a
                # SEARCH_POOL worker and must not wait on sibling workers.
                results = [future.result() for future in
                           [pool.submit(run_query, q) for q in queries]]
        tracks, seen, last_error = [], set(), None
        for found, error in results:
            if found is None:
                last_error = error or last_error
                continue
            for track in found:
                if track["id"] not in seen:
                    seen.add(track["id"])
                    tracks.append(track)
                    if len(tracks) >= limit:
                        break
            if len(tracks) >= limit:
                break
        if not tracks and last_error is not None:
            raise last_error
        # Stable sort: official music releases (Topic/VEVO/official audio) first,
        # the provider's relevance order is kept within equal scores.
        tracks.sort(key=lambda tr: -tr.get("music_score", 0))
        return tracks

    tracks = _with_youtube_proxy(url, search_once)
    cache_set(key, tracks)
    return tracks


def _merge_search_results(soundcloud, youtube, limit):
    """Keep provider order while making alternate versions easy to find."""
    result, seen = [], set()
    sc, yt = iter(soundcloud), iter(youtube)
    while len(result) < limit:
        added = False
        for iterator in (sc, sc, yt):
            for track in iterator:
                if track["id"] not in seen:
                    result.append(track)
                    seen.add(track["id"])
                    added = True
                    break
            if len(result) == limit:
                break
        if not added:
            break
    return result


def _merged_search_key(query, limit):
    """Cache key of the merged+ranked result list (scope-sensitive)."""
    return f"searchm:{soundcloud_cookie_scope()}:{youtube_egress_scope()}:{limit}:{query.lower()}"


def _order_search_results(query, tracks):
    """Final order of a merged result list.

    Both providers are mixed by relevance — the closest match comes first
    no matter where it came from — with a SoundCloud preference on top: the
    same song's SoundCloud copy outranks its YouTube copy (and a close
    SoundCloud match surfaces early), while a CLEARLY better YouTube match
    still wins. The exact query match is then pinned inside the top-3.
    Used by search_tracks on every path — fresh searches and the
    merged-cache fast path — so the order is identical however the answer
    was produced."""
    return pin_exact_match(query, rank_results(query, tracks,
                                               provider_bonus=_soundcloud_bonus))


def _soundcloud_bonus(track):
    # SoundCloud preference: 20 beats YouTube's official-release signal
    # (music_score tops out around +14) so the same song's SoundCloud copy
    # wins — while a clearly closer YouTube match (exact +100) still ranks
    # first, keeping the closest match at the top.
    return 20.0 if track.get("source") == "soundcloud" else 0.0


def search_tracks(query, limit=SEARCH_LIMIT):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    _bot_status.add_search()
    # Fast path: a repeat query answers from one DB row — no provider calls,
    # no network. The merged list was already ranked when it was stored.
    cached = cache_get(_merged_search_key(query, limit), ttl=SEARCH_CACHE_TTL)
    if cached:
        available = [track for track in cached if is_downloadable(track)][:limit]
        if available:
            return remember_tracks(_order_search_results(query, available))
    if not YOUTUBE_SEARCH_ENABLED:
        tracks = _order_search_results(query, remember_tracks(search_soundcloud(query, limit)))
        if tracks:
            cache_set(_merged_search_key(query, limit), tracks)
        return tracks
    futures = {
        "soundcloud": SEARCH_POOL.submit(search_soundcloud, query, limit),
        "youtube": SEARCH_POOL.submit(_search_youtube, query, limit),
    }
    providers = {future: provider for provider, future in futures.items()}
    pending = set(futures.values())
    results, successes = {}, 0
    deadline = time.monotonic() + SEARCH_WAIT_SECONDS

    def collect(finished):
        nonlocal successes
        for future in finished:
            provider = providers[future]
            try:
                results[provider] = future.result()
                successes += 1
            except Exception as e:
                log.warning("%s search unavailable (%s)", provider, type(e).__name__)

    while pending:
        remaining = max(0, deadline - time.monotonic())
        finished, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
        if not finished:
            break
        collect(finished)
        # Both catalogs feed the mixed relevance order, so keep waiting for
        # the still-running provider up to the deadline — it must not be
        # dropped after a short grace just because the other one answered
        # first (a fast YouTube reply used to hide SoundCloud results).
    for future in pending:
        future.cancel()
        log.info("%s search timed out", providers[future])
    tracks = _merge_search_results(results.get("soundcloud", []), results.get("youtube", []), limit)
    if not successes or (not tracks and successes < len(futures)):
        raise RuntimeError("Music search unavailable or incomplete")
    # Mixed relevance order (closest first, SoundCloud preferred for the
    # same song), then the exact query match pinned into the top-3.
    tracks = _order_search_results(query, remember_tracks(tracks))
    if tracks:
        cache_set(_merged_search_key(query, limit), tracks)
    return tracks


@contextmanager
def ram_tempdir():
    """Temporary directory in RAM (/dev/shm) when available."""
    base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
    with tempfile.TemporaryDirectory(dir=base) as d:
        yield d


def fetch_bytes(url, guest=False):
    session = sc_guest_http if guest else http
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return r.content


def parse_m3u8(text, base_url):
    init, segments = None, []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
            raise RuntimeError("Encrypted stream")
        if line.startswith("#EXT-X-MAP") and (m := re.search(r'URI="([^"]+)"', line)):
            init = urljoin(base_url, m.group(1))
        elif line and not line.startswith("#"):
            segments.append(urljoin(base_url, line))
    return init, segments


_MP3_BITRATES = {  # kbps, Layer III: (MPEG-1, MPEG-2/2.5)
    i: b for i, b in enumerate(zip(
        (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
        (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)))
}
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def clean_mp3_segment(seg):
    """Drop per-segment ID3 tags and Xing/Info headers so the joined MP3 has one clean stream."""
    if seg[:3] == b"ID3" and len(seg) > 10:
        size = (seg[6] << 21) | (seg[7] << 14) | (seg[8] << 7) | seg[9]
        seg = seg[10 + size:]
    if len(seg) > 4 and seg[0] == 0xFF and (seg[1] & 0xE0) == 0xE0:
        version, bitrate_idx, rate_idx = (seg[1] >> 3) & 3, seg[2] >> 4, (seg[2] >> 2) & 3
        if version in _MP3_RATES and 0 < bitrate_idx < 15 and rate_idx < 3:
            mpeg1 = version == 3
            bitrate = _MP3_BITRATES[bitrate_idx][0 if mpeg1 else 1] * 1000
            frame_len = (144 if mpeg1 else 72) * bitrate // _MP3_RATES[version][rate_idx] + ((seg[2] >> 1) & 1)
            head = seg[:frame_len]
            if b"Xing" in head or b"Info" in head or b"VBRI" in head:
                seg = seg[frame_len:]
    return seg


def remux_to_m4a(data):
    """Fragmented MP4 (HLS AAC) -> normal M4A. Stream copy, no re-encoding (~0.1 s)."""
    with ram_tempdir() as d:
        src, out = os.path.join(d, "in.mp4"), os.path.join(d, "out.m4a")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-map", "0:a", "-c", "copy",
                        "-movflags", "+faststart", out], capture_output=True, check=True)
        with open(out, "rb") as f:
            return f.read()


def _probe_duration(path):
    """Actual media duration of a file in seconds via ffprobe; None on any failure.

    Used to detect truncated downloads: a cut-off file must never be sent to
    the user as if it were the full track.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, timeout=30)
        return float(out.stdout.decode().strip() or 0) or None
    except Exception:
        return None


def _probe_bytes_duration(data):
    """Duration of an in-memory audio blob. Header parse (media_probe) first
    — no temp file, no ffprobe spawn; ffprobe remains the fallback."""
    duration = _probe_media_bytes(data).get("duration")
    if duration:
        return duration
    with ram_tempdir() as d:
        path = os.path.join(d, "probe")
        with open(path, "wb") as f:
            f.write(data)
        return _probe_duration(path)


def _check_not_truncated(actual_duration, expected_duration, approx_size, actual_size):
    """Raise RuntimeError if the downloaded media is clearly shorter/smaller
    than the source metadata says it should be (i.e. the transfer was cut off)."""
    if expected_duration and actual_duration and actual_duration < expected_duration * 0.9:
        raise RuntimeError(
            f"truncated: got {actual_duration:.0f}s of {expected_duration:.0f}s expected")
    if approx_size and actual_size and actual_size < approx_size * 0.8:
        raise RuntimeError(f"truncated: got {actual_size} bytes of ~{approx_size} expected")


def _fetch_segment(url, guest=False):
    """One HLS segment with retries — a single stalled segment used to abort
    the whole SoundCloud stream and fall back (or fail) mid-download."""
    return with_retry(lambda: fetch_bytes(url, guest=guest), attempts=3, base_delay=0.5,
                      log_ctx="segment")


def download_audio_direct(track):
    """Return (audio_bytes, ext) using the SoundCloud API and parallel HLS download."""
    tc = pick_transcoding(track.get("transcodings") or [])
    if not tc or track.get("policy") == "SNIP":
        raise ProtectedTrackError("No full stream")
    guest = track.get("auth_mode") == "guest"
    params = {"track_authorization": track["auth"]} if track.get("auth") else {}
    stream_url = sc_get(tc["url"], _guest=guest, **params)["url"]
    if "/preview/" in stream_url.lower() or re.search(r"/(?:preview|playlist)/0/30/", stream_url.lower()):
        raise ProtectedTrackError("Only a preview is available")
    is_mp3 = "mpeg" in tc["mime"].lower() or tc["preset"].lower().startswith("mp3")
    if tc["protocol"].lower() in ("progressive", "http"):
        data = _fetch_segment(stream_url, guest=guest)
    else:
        response = (sc_guest_http if guest else http).get(stream_url, timeout=15)
        response.raise_for_status()
        init, segments = parse_m3u8(response.text, stream_url)
        if not segments:
            raise RuntimeError("Empty audio playlist")
        parts = list(SEGMENT_POOL.map(functools.partial(_fetch_segment, guest=guest),
                                      ([init] if init else []) + segments))
        if is_mp3:
            parts = [clean_mp3_segment(p) for p in parts]
        data = b"".join(parts)
    # Verify the joined stream is the full track, not a cut-off transfer.
    _check_not_truncated(_probe_bytes_duration(data), track.get("duration") or 0, 0, 0)
    if is_mp3:
        return data, "mp3"  # MP3 segments simply concatenate into a valid MP3
    return remux_to_m4a(data), "m4a"


def download_audio_ytdlp(url, source="soundcloud", original_only=False, guest=False):
    """yt-dlp audio download with proxy fallback (inside _with_youtube_proxy) plus
    one full retry for transient failures (timeouts, truncated transfers) — every
    attempt uses a fresh temp dir, so partial files are never reused."""
    attempts = 2
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return _with_youtube_proxy(
                url, lambda proxy: _download_audio_ytdlp_once(url, source, original_only, guest, proxy))
        except (yt_dlp.utils.DownloadError, RuntimeError) as e:
            text = str(e)
            if _availability_reason(e) or "larger than 50 MB" in text or "Only a preview" in text:
                raise  # permanent (DRM/region/age-gate/size) — retrying would not help
            last_error = e
            if attempt < attempts:
                log.info("audio download attempt %d/%d failed (%s); retrying",
                         attempt, attempts, type(e).__name__)
    raise last_error


def _download_audio_ytdlp_once(url, source, original_only, guest, proxy):
    # Every retry gets a fresh directory: partial signed media is never reused on another IP.
    with ram_tempdir() as d:
        if original_only:
            audio_format = "download"
        elif source == "soundcloud":
            # yt-dlp labels previews in format_id; never silently send a 30-second clip.
            audio_format = ('bestaudio[ext=mp3][format_id!*="preview"]/'
                            'bestaudio[ext=m4a][format_id!*="preview"]/'
                            'bestaudio[format_id!*="preview"]')
        else:
            # Some YouTube videos expose only a combined audio/video format.
            # Keep the legacy audio path, but allow yt-dlp's documented /best fallback.
            audio_format = "bestaudio[ext=m4a]/bestaudio/best"
        opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "format": audio_format,
            "outtmpl": os.path.join(d, "audio.%(ext)s"), "max_filesize": MAX_UPLOAD_BYTES,
            "socket_timeout": 30, "retries": 3, "fragment_retries": 10,
            "js_runtimes": _js_runtimes(),
            "ffmpeg_location": _ffmpeg_exe() or "ffmpeg",
            "match_filter": yt_dlp.utils.match_filter_func(f"!is_live & duration <=? {MAX_TRACK_SECONDS}"),
        }
        if source == "youtube":
            # YouTube audio is usually DASH/HLS: parallel fragments + big chunks make
            # the transfer much faster and far less likely to stall mid-stream
            # (the "audio gets cut off" symptom on HF's blocked/slow egress).
            opts.update({"concurrent_fragment_downloads": 8,
                         "http_chunk_size": 4 * 1024 * 1024,
                         "hls_prefer_native": True})
        if proxy is not None:
            opts["proxy"] = proxy
            if proxy:
                # ffmpeg cannot use SOCKS directly; prefer yt-dlp's native HLS downloader.
                opts.update({"socket_timeout": 15, "hls_prefer_native": True, "logger": _YTDLP_PROXY_LOGGER})
        with ytdlp_options_for_url(url, opts, guest=guest) as cookie_opts:
            with yt_dlp.YoutubeDL(cookie_opts) as ydl:
                info = ydl.extract_info(url, download=True) or {}
        files = sorted(f for f in glob.glob(os.path.join(d, "audio.*"))
                       if not f.endswith((".part", ".ytdl", ".json", ".temp")))
        if not files:
            size = info.get("filesize") or info.get("filesize_approx") or 0
            if size > MAX_UPLOAD_BYTES:
                raise RuntimeError("File is larger than 50 MB")
            raise RuntimeError("Download failed")
        path = files[0]
        size = os.path.getsize(path)
        if size > MAX_UPLOAD_BYTES:
            raise RuntimeError("File is larger than 50 MB")
        # Truncation guard: compare the real media duration/size with the metadata.
        # A transfer that was cut off (stalled fragment, dropped proxy connection)
        # must trigger a retry, not be sent to the user as a "complete" track.
        expected_dur = info.get("duration") or 0
        approx_size = info.get("filesize") or info.get("filesize_approx") or 0
        actual_dur = _probe_duration(path) if (expected_dur or approx_size) else None
        _check_not_truncated(actual_dur, expected_dur, approx_size, size)
        ext = path.rsplit(".", 1)[-1].lower()
        with open(path, "rb") as f:
            data = f.read()
    if ext not in ("mp3", "m4a"):
        data, ext = to_mp3(data), "mp3"
    return data, ext


def _availability_reason(error):
    if getattr(error, "key", None) == "err_drm":
        return "drm"
    if getattr(error, "key", None) == "err_region":
        return "region"
    text = str(error).lower()
    if "drm" in text and ("protect" in text or "encrypt" in text):
        return "drm"
    if any(phrase in text for phrase in (
            "geo restrict", "geo-restrict", "georestrict", "not available in your country",
            "not available in this country", "not available in your region", "not available in your location",
            "blocked in your country",
            "not made this video available in your country", "not available from your location")):
        return "region"
    if any(phrase in text for phrase in (
            # A selector/format mismatch is retryable (another client, route or
            # yt-dlp update may expose a usable format), not permanent unavailability.
            "only a preview", "this track is not available",
            "this video is unavailable", "video unavailable")):
        return "unavailable"
    return None


def download_audio(track):
    source = track.get("source", "soundcloud")
    original_only = source == "soundcloud" and track.get("policy") == "SNIP"
    if original_only and not track.get("has_original"):
        raise ProtectedTrackError("Only a preview is available")
    tc = pick_transcoding(track.get("transcodings") or []) if source == "soundcloud" else None
    if tc and not _is_opus(tc) and not original_only:
        try:
            return download_audio_direct(track)
        except Exception as e:
            log.info("direct download unavailable (%s), trying yt-dlp", type(e).__name__)
    try:
        return download_audio_ytdlp(track["url"], source=source, original_only=original_only,
                                    guest=track.get("auth_mode") == "guest")
    except (yt_dlp.utils.DownloadError, RuntimeError) as e:
        fallback_inconclusive = False
        if source == "youtube" and COBALT_API_URL:
            try:
                return _audio_cobalt(track["url"]), "mp3"
            except Exception as fallback_error:
                log.info("cobalt audio fallback unavailable (%s)", type(fallback_error).__name__)
                fallback_inconclusive = not _availability_reason(fallback_error)
        reason = _availability_reason(e)
        if isinstance(e, yt_dlp.utils.DownloadError) and reason and (reason == "drm" or not fallback_inconclusive):
            raise ProtectedTrackError(str(e)) from e
        raise


def fetch_cover(url):
    """Album art in memory: (jpeg_500_bytes, telegram_thumb_bytesio) or (None, None)."""
    if not url:
        return None, None
    try:
        img = Image.open(io.BytesIO(fetch_bytes(url))).convert("RGB")
    except Exception as e:
        log.warning("cover download failed: %s", e)
        return None, None
    cover = io.BytesIO()
    img.resize((500, 500)).save(cover, "JPEG", quality=90)
    thumb = io.BytesIO()
    img.resize((320, 320)).save(thumb, "JPEG", quality=85)  # Telegram: JPEG, <=320px, <200 KB
    thumb.seek(0)
    thumb.name = "thumb.jpg"
    return cover.getvalue(), thumb


def tag_audio(data, ext, track, cover):
    """Write title/artist and embed album art — in memory with mutagen."""
    bio = io.BytesIO(data)
    try:
        if ext == "mp3":
            try:
                tags = ID3(bio)
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("APIC")
            tags.add(TIT2(encoding=3, text=track["title"]))
            tags.add(TPE1(encoding=3, text=track["artist"]))
            if cover:
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
            bio.seek(0)
            tags.save(bio, v2_version=3)
        else:
            m4a = MP4(bio)
            m4a["\xa9nam"] = [track["title"]]
            m4a["\xa9ART"] = [track["artist"]]
            if cover:
                m4a["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
            bio.seek(0)
            m4a.save(bio)
        return bio.getvalue()
    except Exception as e:
        log.warning("tagging failed: %s", e)
        return data


# ---------- track registry, related tracks, lyrics ----------

_tracks = OrderedDict()  # source-specific id -> track (for inline mode, deep links, "Similar")
_tracks_lock = threading.Lock()


_tracks = OrderedDict()  # source-specific id -> track (for inline mode, deep links, "Similar")
_tracks_lock = threading.Lock()


def remember_tracks(tracks):
    youtube = {}
    with _tracks_lock:
        for tr in tracks:
            # Keep a snapshot: a cached dict may be the same object we clean below.
            before = dict(tr)
            # Also clean entries restored from an older persistent cache.
            for field in ("name", "title", "artist"):
                if field in tr:
                    tr[field] = strip_emojis(tr[field])
            if not tr.get("title"):
                tr["title"] = "Unknown title"
            if not tr.get("artist"):
                tr["artist"] = "Unknown artist"
            if tr.get("id"):
                _tracks[tr["id"]] = tr
                _tracks.move_to_end(tr["id"])
            if tr.get("source") == "youtube" and tr.get("id"):
                key = "yttrack:" + tr["id"]
                # Search cache hits still pass through the in-memory registry. Avoid
                # rewriting the persistent JSON when the restored track is unchanged.
                if cache_get(key, ttl=None) != before:
                    youtube[key] = tr
        while len(_tracks) > 5000:
            _tracks.popitem(last=False)
    # Inline and deep-link buttons may be used after the in-memory registry is gone.
    # One batch fsync is much faster than rewriting the whole JSON file per result.
    if youtube:
        cache_set_many(youtube)
    return tracks


def get_track(track_id):
    with _tracks_lock:
        track = _tracks.get(track_id)
    if track is not None:
        return track
    if re.fullmatch(r"yt_[A-Za-z0-9_-]{11}", track_id):
        track = cache_get("yttrack:" + track_id, ttl=None)
        if track is None:
            url = f"https://www.youtube.com/watch?v={track_id[3:]}"
            with ytdlp_options_for_url(url, _youtube_options()) as opts:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    track = youtube_track_from_entry(ydl.extract_info(url, download=False) or {})
        if track is None:
            raise LookupError("YouTube track is no longer available")
    else:
        guest_match = re.fullmatch(r"sg_(\d+)", track_id)
        guest = bool(guest_match)
        sc_id = guest_match.group(1) if guest else track_id
        track = track_from_api(sc_get(f"{SC_API}/tracks/{sc_id}", _guest=guest))
        if guest:
            track["auth_mode"] = "guest"
            track["id"] = "sg_" + track["soundcloud_id"]
    remember_tracks([track])
    return track


def related_tracks(track_id, limit=SEARCH_LIMIT):
    if track_id.startswith("yt_"):
        base = get_track(track_id)
        return [track for track in search_tracks(base["artist"], limit + 1) if track["id"] != track_id][:limit]
    base = get_track(track_id)
    guest = base.get("auth_mode") == "guest"
    scope = "guest" if guest else soundcloud_cookie_scope()
    key = f"related2:{scope}:{track_id}"
    cached = cache_get(key, ttl=SEARCH_CACHE_TTL)
    if cached is None:
        sc_id = base.get("soundcloud_id") or track_id
        data = sc_get(f"{SC_API}/tracks/{sc_id}/related", _guest=guest, limit=limit * 2, offset=0)
        cached = _tracks_from_collection(data.get("collection"), guest=guest)[:limit]
        cache_set(key, cached)
    return remember_tracks([t for t in cached if is_downloadable(t)])


LRCLIB_HEADERS = {"User-Agent": "Musics Telegram bot (https://github.com/ahmadjon09/Musics)",
                  "Origin": None, "Referer": None}


def fetch_lyrics(artist="", title="", query=""):
    """Plain lyrics from lrclib.net (free, no API key). Returns (lyrics, artist, title) or None."""
    artist, title, query = strip_emojis(artist), strip_emojis(title), strip_emojis(query)
    key = "lyrics:" + (query or f"{artist}|{title}").lower()
    cached = cache_get(key, ttl=7 * CACHE_TTL)
    if cached is not None:
        return tuple(strip_emojis(part) for part in cached) if cached else None
    attempts = [{"q": query}] if query else [{"track_name": title, "artist_name": artist},
                                             {"q": f"{artist} {title}"}]
    found = None
    for params in attempts:
        try:
            r = http.get("https://lrclib.net/api/search", params=params, headers=LRCLIB_HEADERS, timeout=10)
            items = r.json() if r.ok else []
        except (requests.RequestException, ValueError):
            items = []
        hit = next((i for i in items if i.get("plainLyrics")), None)
        if hit:
            found = (strip_emojis(hit["plainLyrics"]), strip_emojis(hit.get("artistName") or artist),
                     strip_emojis(hit.get("trackName") or title))
            break
    cache_set(key, list(found) if found else [])
    return found


# ==========================================
# MEDIA DOWNLOADER — cobalt (self-hosted) with a yt-dlp fallback
# ==========================================
# Videos, photos and carousels from TikTok, Instagram, YouTube, X, Facebook, Reddit,
# Pinterest, Threads, VK... Everything is downloaded into RAM and capped at the
# 50 MB bot upload limit.

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
MAX_CAROUSEL_ITEMS = 30
MEDIA_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="media")
# Individual carousel items (photos AND videos of one post) download in
# parallel on their own pool: a source fallback already runs on MEDIA_POOL,
# so nested item fetches must not compete with the fallback workers.
ITEM_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="item")

web = requests.Session()  # no SoundCloud Origin/Referer headers
web.headers["User-Agent"] = http.headers["User-Agent"]
web.mount("https://", requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=32, max_retries=2))

VIDEO_EXT = {"mp4", "m4v", "mov", "webm", "mkv"}
PHOTO_EXT = {"jpg", "jpeg", "png", "webp"}
AUDIO_EXT = {"mp3", "m4a", "ogg", "opus", "wav", "aac", "flac"}


class MediaError(Exception):
    """Download error for the user; `key` is the i18n text key (see i18n.py)."""

    def __init__(self, key="err_download"):
        self.key = key
        super().__init__(key)


class TooBigError(MediaError):
    def __init__(self):
        super().__init__("err_too_big")


# part of a cobalt error code -> i18n key of the message for the user
COBALT_MESSAGES = [
    ("drm", "err_drm"),
    ("region", "err_region"),
    ("geo", "err_region"),
    ("private", "err_private"),
    ("age", "err_age"),
    ("too_long", "err_too_long"),
    ("unavailable", "err_unavailable"),
    ("empty", "err_empty"),
    ("link.unsupported", "err_unsupported"),
    ("service.disabled", "err_unsupported"),
    ("link.invalid", "err_invalid_link"),
    ("rate_exceeded", "err_rate"),
]


class CobaltError(MediaError):
    def __init__(self, code):
        self.code = code
        super().__init__(next((k for part, k in COBALT_MESSAGES if part in code), "err_download"))


def find_url(text):
    m = URL_RE.search(text or "")
    return m.group(0).rstrip(").,!?»\u201d") if m else None


def _ext(name):
    name = (name or "").split("?")[0].lower()
    return name.rsplit(".", 1)[-1] if "." in name else ""


def media_kind(name="", content_type=""):
    ext, ct = _ext(name), (content_type or "").lower()
    if ext == "gif" or ct == "image/gif":
        return "animation"
    if ct.startswith("image/"):
        return "photo"
    if ct.startswith("video/") or ext in VIDEO_EXT:
        return "video"
    if ext in PHOTO_EXT or ct.startswith("image/"):
        return "photo"
    if ext in AUDIO_EXT or ct.startswith("audio/"):
        return "audio"
    return "document"


def media_item(kind, data, name):
    return {"kind": kind, "data": data, "name": strip_emojis(name)}


def fetch_limited(url, limit=MAX_UPLOAD_BYTES):
    """Stream a file into RAM; raise TooBigError past `limit`. Returns (bytes, content_type)."""
    with web.get(url, stream=True, timeout=(15, 90)) as r:
        r.raise_for_status()
        if int(r.headers.get("Content-Length") or 0) > limit:
            raise TooBigError()
        if int(r.headers.get("Estimated-Content-Length") or 0) > limit * 1.15:  # cobalt tunnels
            raise TooBigError()
        buf = bytearray()
        for chunk in r.iter_content(256 * 1024):
            buf += chunk
            if len(buf) > limit:
                raise TooBigError()
        return bytes(buf), r.headers.get("Content-Type", "")


def _fetch_items_parallel(refs, build, label="carousel item"):
    """Fetch every item of a carousel concurrently on ITEM_POOL.

    Photos AND videos of a post download at the same time instead of
    one-by-one, and the order of `refs` is preserved. `build(ref)` downloads
    the bytes itself and returns a media_item — or None to skip the ref.
    TooBigError (over the upload cap) propagates to the caller; any other
    per-ref failure is logged and skipped, like the old serial loops.
    """
    def worker(ref):
        try:
            return build(ref)
        except TooBigError:
            raise
        except Exception as e:
            log.info("%s failed (%s)", label, type(e).__name__)
            return None

    return [item for item in ITEM_POOL.map(worker, refs) if item]


def cobalt_request(url, **options):
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if COBALT_API_KEY:
        headers["Authorization"] = f"Api-Key {COBALT_API_KEY}"
    body = {"url": url, "videoQuality": "720", "youtubeVideoCodec": "h264", "filenameStyle": "basic",
            # Server-side tunnel/remux (never bounce streams back at us) and
            # no HEVC (Telegram clients refuse it in videos sent by bots).
            "localProcessing": "disabled", "allowH265": False}
    body.update(options)
    last_error = None
    for attempt in range(2):  # one retry on transient transport/5xx failures
        try:
            r = web.post(COBALT_API_URL, json=body, headers=headers, timeout=(10, 60))
        except requests.RequestException as e:
            last_error = e
            time.sleep(0.5)
            continue
        if r.status_code >= 500 and attempt == 0:
            last_error = RuntimeError(f"cobalt HTTP {r.status_code}")
            time.sleep(0.5)
            continue
        try:
            data = r.json()
        except ValueError:
            raise RuntimeError(f"cobalt returned HTTP {r.status_code}") from None
        if data.get("status") == "error":
            raise CobaltError((data.get("error") or {}).get("code") or "error.unknown")
        return data
    raise RuntimeError(f"cobalt request failed ({type(last_error).__name__})") from last_error


PICKER_KINDS = {"photo": "photo", "video": "video", "gif": "animation"}
PICKER_EXT = {"photo": "jpg", "video": "mp4", "animation": "mp4"}


def _fetch_picker_entry(index, entry):
    kind = PICKER_KINDS.get(entry.get("type"), "photo")
    try:
        data, ctype = fetch_limited(entry["url"])
    except Exception as e:  # skip one broken / too big slide, keep the rest
        log.info("carousel item %d skipped: %s", index, e)
        return None
    # Trust the BYTES over the picker label: X serves GIFs as silent MP4 and
    # cobalt picker entries for carousels can be mislabelled — a GIF saved
    # as .mp4 (or an MP4 as .jpg) is exactly what Telegram refuses to send.
    real = sniff_kind(data)
    if real:
        kind = real
    elif kind == "photo" and ctype.startswith("video/"):
        kind = "video"
    ext = _ext(entry["url"])
    if kind == "animation" and data[:6] in (b"GIF87a", b"GIF89a"):
        ext = "gif"
    elif ext not in PHOTO_EXT | VIDEO_EXT or (kind == "video" and ext == "gif") \
            or (kind == "animation" and ext in VIDEO_EXT):
        ext = PICKER_EXT[kind]
    return media_item(kind, data, f"{index:02d}.{ext}")


def _media_cobalt(url):
    for quality in ("720", "480", "360"):
        # Keep YouTube extraction and media transfer on the cobalt server's IP.
        data = cobalt_request(url, videoQuality=quality, **({"alwaysProxy": True} if is_youtube_url(url) else {}))
        status = data.get("status")
        if status in ("tunnel", "redirect"):
            name = data.get("filename") or "download"
            try:
                blob, ctype = fetch_limited(data["url"])
            except TooBigError:
                if _ext(name) and media_kind(name) != "video":
                    raise
                log.info("%sp is over 50 MB, trying lower quality", quality)
                continue
            kind = media_kind(name, ctype)
            if not _ext(name):
                name += {"photo": ".jpg", "video": ".mp4", "animation": ".gif", "audio": ".mp3"}.get(kind, "")
            return {"items": [media_item(kind, blob, name)], "title": None}
        if status == "picker":
            entries = [p for p in data.get("picker") or [] if p.get("url")][:MAX_CAROUSEL_ITEMS]
            items = [i for i in ITEM_POOL.map(_fetch_picker_entry, range(1, len(entries) + 1), entries) if i]
            if data.get("audio"):  # TikTok photo slideshows come with their sound
                try:
                    blob, _ = fetch_limited(data["audio"])
                    items.append(media_item("audio", blob, data.get("audioFilename") or "audio.mp3"))
                except Exception as e:
                    log.info("slideshow audio skipped: %s", e)
            if not items:
                raise MediaError("err_nothing")
            return {"items": items, "title": None}
        if status == "local-processing":
            return _media_cobalt_local(data)
        raise RuntimeError(f"unexpected cobalt status: {status}")
    raise TooBigError()


def _media_cobalt_local(data):
    """Cobalt ``local-processing`` response (docs: type merge/mute/audio/gif/
    remux, ``tunnel`` URL array, ``output.filename``): the instance hands us
    streams to finish locally. Our requests ask for server tunnels, so this
    is a safety net for instances that answer local-processing anyway —
    merge/remux happens in one ffmpeg pass."""
    tunnels = [u for u in data.get("tunnel") or [] if u]
    output = data.get("output") or {}
    filename = output.get("filename") or "download"
    kind = data.get("type")
    if not tunnels:
        raise RuntimeError("cobalt local-processing without tunnels")
    if kind == "merge" and len(tunnels) >= 2:
        with ram_tempdir() as d:
            vpath, apath = os.path.join(d, "video"), os.path.join(d, "audio")
            dst = os.path.join(d, "merged.mp4")
            for path, url in ((vpath, tunnels[0]), (apath, tunnels[1])):
                blob, _ = fetch_limited(url)
                with open(path, "wb") as f:
                    f.write(blob)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", vpath, "-i", apath,
                            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                            "-movflags", "+faststart", dst], check=True, capture_output=True)
            with open(dst, "rb") as f:
                blob = f.read()
        return {"items": [media_item("video", blob, filename if _ext(filename) else "merged.mp4")],
                "title": None}
    blob, ctype = fetch_limited(tunnels[0])
    if kind == "remux":
        with ram_tempdir() as d:
            src, dst = os.path.join(d, "in"), os.path.join(d, "out.mp4")
            with open(src, "wb") as f:
                f.write(blob)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src,
                            "-c", "copy", "-movflags", "+faststart", dst],
                           check=True, capture_output=True)
            with open(dst, "rb") as f:
                blob = f.read()
        return {"items": [media_item("video", blob, filename if _ext(filename) else "video.mp4")],
                "title": None}
    sniffed = sniff_kind(blob) or media_kind(filename, ctype)
    return {"items": [media_item(sniffed, blob, filename)], "title": None}


def _ytdlp_error(e):
    text = str(e)
    reason = _availability_reason(e)
    if reason == "drm":
        return MediaError("err_drm")
    if reason == "region":
        return MediaError("err_region")
    if "Unsupported URL" in text:
        return MediaError("err_unsupported")
    if "Private" in text or "private" in text:
        return MediaError("err_private")
    if "Sign in" in text or "login" in text.lower():
        return MediaError("err_login")
    lowered = text.lower()
    if "[facebook]" in lowered and "parse" in lowered:
        # yt-dlp's Facebook extractor dies on the anonymous login wall with a
        # generic "Cannot parse data" instead of naming the login requirement
        # (yt-dlp#18016) — tell the user what is actually needed.
        return MediaError("err_login")
    if "[instagram" in lowered and ("parse" in lowered or "json" in lowered):
        # Rejected-cookie sessions make Instagram serve the login page as
        # JSON-parse bait; after the cookie-less retry this means login-gated.
        return MediaError("err_login")
    return None


def _pinterest_photo(url, opts):
    """Pinterest image pins have thumbnails but no video formats in yt-dlp."""
    host = (urlparse(url).hostname or "").lower()
    if not (host == "pin.it" or host == "pinterest.com" or host.endswith(".pinterest.com")
            or re.fullmatch(r"(?:www\.)?pinterest\.[a-z.]+", host)):
        return None
    probe_opts = {**opts, "skip_download": True, "ignore_no_formats_error": True}
    with yt_dlp.YoutubeDL(probe_opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    # Never substitute a video pin's thumbnail for the video itself.
    if info.get("formats") or info.get("url") or info.get("entries"):
        return None
    thumbs = [t for t in info.get("thumbnails") or [] if t.get("url")]
    thumbs.sort(key=lambda t: (t.get("width") or 0) * (t.get("height") or 0), reverse=True)
    for thumb in thumbs:
        try:
            blob, ctype = fetch_limited(thumb["url"])
            if not ctype.lower().startswith("image/"):
                continue
            ext = _ext(thumb["url"])
            return {"items": [media_item("photo", blob, "pinterest." + (ext if ext in PHOTO_EXT else "jpg"))],
                    "title": strip_emojis(info.get("title")) or None}
        except TooBigError:
            raise
        except Exception as e:
            log.info("Pinterest image failed: %s", e)
    return None


def _x_photo_fallback(url, opts):
    """Photo-only X posts (incl. multi-photo carousels): yt-dlp finds no
    video formats. Try fxtwitter's media.photos first (ordered, full-size,
    reliable), then the oEmbed/status-page scrape."""
    if not is_x_url(url):
        return None
    try:
        urls = x_photo_urls_fx(url) or x_photo_urls(url)
    except Exception as e:
        log.info("X photo fallback failed (%s)", type(e).__name__)
        return None
    refs, seen = [], set()
    for img_url in urls:
        if not img_url or img_url in seen:
            continue
        seen.add(img_url)
        refs.append(img_url)
        if len(refs) >= MAX_CAROUSEL_ITEMS:
            break

    def build(img_url):
        blob, ctype = fetch_limited(img_url)
        if not ctype.lower().startswith("image/"):
            return None
        ext = _ext(img_url)
        return media_item("photo", blob, "x." + (ext if ext in PHOTO_EXT else "jpg"))

    items = _fetch_items_parallel(refs, build, label="X photo")
    if not items:
        return None
    return {"items": items, "title": None}


def _facebook_photo_fallback(url, opts):
    """Facebook posts with no video formats: gallery-dl returns the photos."""
    if not is_facebook_post(url):
        return None
    cookie_file = GALLERY_DL_COOKIE_FILE or YTDLP_COOKIE_FILE or None
    try:
        # Must finish inside the facebook SOURCE_TIMEOUTS budget (60 s).
        photo_refs = download_facebook_photos(url, cookie_file=cookie_file, timeout=50)
    except GalleryDlError as e:
        log.info("Facebook gallery-dl failed (%s)", e)
        return None
    except Exception as e:
        log.info("Facebook gallery-dl unexpected error (%s)", type(e).__name__)
        return None
    refs, seen = [], set()
    for ref in photo_refs:
        img_url = ref.get("url")
        if not img_url or img_url in seen:
            continue
        seen.add(img_url)
        refs.append(ref)
        if len(refs) >= MAX_CAROUSEL_ITEMS:
            break

    def build(ref):
        img_url = ref.get("url")
        blob, ctype = fetch_limited(img_url)
        if ctype.lower().startswith("video/") or _ext(img_url) in VIDEO_EXT:
            # gallery-dl can return the post's video too — yt-dlp already
            # failed here, so send what we got instead of dropping it.
            ext = _ext(img_url) or "mp4"
            return media_item("video", blob, "facebook." + (ext if ext in VIDEO_EXT else "mp4"))
        if ctype.lower().startswith("image/"):
            ext = _ext(ref.get("name") or img_url)
            if ext not in PHOTO_EXT:
                ext = "jpg"
            return media_item("photo", blob, "facebook." + ext)
        return None  # neither an image nor a video — skip it

    # Photos and videos of the post download concurrently (ITEM_POOL).
    items = _fetch_items_parallel(refs, build, label="Facebook photo")
    if not items:
        return None
    return {"items": items, "title": None}


def _media_ytdlp(url):
    return _with_youtube_proxy(url, lambda proxy: _media_ytdlp_once(url, proxy))


# ---------- per-source timeouts and fallbacks ----------

# Hard ceiling for one source-specific fallback attempt (seconds). The primary
# yt-dlp extraction is bounded by its own socket_timeout/retries.
SOURCE_TIMEOUTS = {"pinterest": 45, "x": 90, "facebook": 60, "instagram": 45,
                   "threads": 90, "telegram": 60, "bluesky": 90, "tumblr": 90,
                   "reddit": 90, "imgur": 90, "mastodon": 90,
                   "default": 60}


def _source_kind(url):
    if is_pinterest_url(url):
        return "pinterest"
    if is_x_url(url):
        return "x"
    if is_facebook_url(url):
        return "facebook"
    if is_instagram_post(url) or is_instagram_story(url):
        return "instagram"
    if is_threads_url(url):
        return "threads"
    if is_telegram_post_url(url):
        return "telegram"
    kind = gallery_kind(url)
    if kind:
        return kind
    return "default"


class _SourceTimeout(Exception):
    """One source fallback exceeded its SOURCE_TIMEOUTS budget."""


def _run_source(fn, url, opts=None):
    """Run one source fallback on the media pool with a hard timeout.

    Raises :class:`_SourceTimeout` when the attempt exceeds its per-source
    budget (the worker keeps running out its own bounded network calls); any
    other exception propagates so the caller can try the next fallback.
    `fn(url, opts)` must be best-effort and never raise anything the user
    should see directly — except TooBigError, which the caller re-raises.
    """
    timeout = SOURCE_TIMEOUTS.get(_source_kind(url), SOURCE_TIMEOUTS["default"])
    future = MEDIA_POOL.submit(fn, url, opts)
    try:
        return future.result(timeout=timeout)
    except PoolTimeoutError:
        log.info("source fallback %s timed out after %ss (%s)",
                 getattr(fn, "__name__", fn), timeout, _source_kind(url))
        future.cancel()
        raise _SourceTimeout() from None


def _is_timeout_error(error):
    text = str(error).lower()
    return any(word in text for word in ("timed out", "timeout", "time-out",
                                         "read operation timed"))


def _source_video_item(video_url, name):
    """Download a direct video URL found by a source fallback into items.

    HLS manifests are handed to yt-dlp (it demuxes them into one MP4);
    progressive MP4s stream straight into RAM through the bounded downloader.
    """
    if ".m3u8" in video_url.lower():
        with ram_tempdir() as d:
            opts = {
                "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
                "outtmpl": os.path.join(d, "video.%(ext)s"),
                "format": ("bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/"
                           "bv*[height<=720]+ba/b"),
                "merge_output_format": "mp4", "ffmpeg_location": _ffmpeg_exe() or "ffmpeg",
                "max_filesize": MAX_UPLOAD_BYTES,
                "socket_timeout": 15, "retries": 1, "js_runtimes": _js_runtimes(),
                "concurrent_fragment_downloads": 8,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(video_url, download=True)
            files = sorted(f for f in glob.glob(os.path.join(d, "video.*"))
                           if not f.endswith((".part", ".ytdl", ".json", ".temp")))
            if not files:
                return None
            if os.path.getsize(files[0]) > MAX_UPLOAD_BYTES:
                raise TooBigError()
            with open(files[0], "rb") as f:
                data = f.read()
            ext = _ext(files[0]) or "mp4"
            return {"items": [media_item(media_kind(files[0]), data, f"{name}.{ext}")],
                    "title": None}
    blob, ctype = fetch_limited(video_url)
    # Bytes beat labels: a real GIF stored under an .mp4 name (and vice
    # versa) is what made Telegram refuse X GIFs and carousel GIFs.
    kind = sniff_kind(blob) or media_kind(name + ".mp4", ctype)
    if kind not in ("video", "animation"):
        kind = "video"
    ext = "gif" if kind == "animation" and blob[:6] in (b"GIF87a", b"GIF89a") else "mp4"
    return {"items": [media_item(kind, blob, f"{name}.{ext}")], "title": None}


def _pinterest_video_fallback(url, opts=None):
    """Pinterest: any pin → direct MP4 (or m3u8) from the pin page JSON.

    yt-dlp's Pinterest extractor hits the fake-404 issue (#13554) on many
    video pins; the page scan is cookie-free and works for public pins.
    """
    if not is_pinterest_url(url):
        return None
    video_url = pinterest_media_url(url)
    if not video_url:
        return None
    return _source_video_item(video_url, "pinterest")


def _x_video_fallback(url, opts=None):
    """X/Twitter: best-bitrate MP4 of the tweet's video (or GIF) via fxtwitter.

    Used only when yt-dlp found no formats (private/geo/syndication quirks);
    picks the highest-bitrate variant so quality matches the post. GIF
    tweets surface under fxtwitter's ``media.gif`` — X stores them as
    silent MP4s, and they are sent back as Telegram animations.
    """
    if not is_x_url(url):
        return None
    for variant in x_media_variants(url):
        try:
            result = _source_video_item(variant["url"], "x")
        except TooBigError:
            raise
        except Exception as e:
            log.info("X variant download failed (%s)", type(e).__name__)
            continue
        if result:
            if variant.get("gif"):
                for item in result["items"]:
                    if item["kind"] == "video":
                        item["kind"] = "animation"
            return result
    return None


def _x_media_fallback(url, opts=None):
    """X/Twitter: every attachment of the post, IN ORDER — photos, videos
    and GIFs mixed — via the mirror status APIs (x_media_entries:
    FxTwitter v2/legacy, then VxTwitter). This is the route that still
    works when yt-dlp's GraphQL is blocked from this IP (its syndication
    fallback now answers 403) and for photo posts yt-dlp drops entirely.
    Runs only when cobalt/yt-dlp produced nothing."""
    if not is_x_url(url):
        return None
    entries = x_media_entries(url)[:MAX_CAROUSEL_ITEMS]
    if not entries:
        return None
    items = []
    saw_too_big = False
    for entry in entries:
        if entry["kind"] == "photo":
            try:
                blob, ctype = fetch_limited(entry["url"])
            except TooBigError:
                saw_too_big = True
                continue
            except Exception as e:
                log.info("X photo download failed (%s)", type(e).__name__)
                continue
            kind = sniff_kind(blob) or media_kind(entry["url"], ctype)
            if kind == "document":
                continue
            ext = _ext(entry["url"])
            if kind == "animation" and blob[:6] in (b"GIF87a", b"GIF89a"):
                ext = "gif"
            elif ext not in PHOTO_EXT | VIDEO_EXT | AUDIO_EXT:
                ext = {"photo": "jpg", "video": "mp4", "animation": "mp4", "audio": "mp3"}.get(kind, "bin")
            items.append(media_item(kind, blob, f"x.{ext}"))
            continue
        # video / gif: variants best-first (a too-big best variant falls
        # through to smaller ones instead of failing the whole post)
        got = None
        for variant in entry.get("variants") or [{"url": entry["url"]}]:
            try:
                got = _source_video_item(variant["url"], "x")
            except TooBigError:
                saw_too_big = True
                continue
            except Exception as e:
                log.info("X variant download failed (%s)", type(e).__name__)
                continue
            if got:
                break
        if got:
            if entry["kind"] == "gif":
                for item in got["items"]:
                    if item["kind"] == "video":
                        item["kind"] = "animation"
            items.extend(got["items"])
        if len(items) >= MAX_CAROUSEL_ITEMS:
            break
    if items:
        return {"items": items, "title": None}
    if saw_too_big:
        raise TooBigError()
    return None


def _x_gallery_fallback(url, opts=None):
    """X via gallery-dl — only with a configured cookie jar: X's guest API
    is unreliable from datacenter IPs, but with session cookies
    gallery-dl's twitter extractor resolves posts every other route misses."""
    if not is_x_url(url):
        return None
    cookie_file = GALLERY_DL_COOKIE_FILE or YTDLP_COOKIE_FILE or None
    if not cookie_file:
        return None
    try:
        refs = download_gallery_refs(url, cookie_file=cookie_file, timeout=25)
    except Exception as e:
        log.info("gallery-dl X fallback failed (%s)", type(e).__name__)
        return None
    items = _items_from_media_urls([r["url"] for r in refs][:MAX_CAROUSEL_ITEMS], "x-gallery")
    return {"items": items, "title": None} if items else None


def _facebook_video_fallback(url, opts=None):
    """Facebook video/reel: direct MP4 from the page's playable_url JSON."""
    if not (is_facebook_video(url) or is_facebook_post(url)):
        return None
    video_url = facebook_video_url(url, cookie_file=GALLERY_DL_COOKIE_FILE or YTDLP_COOKIE_FILE or None)
    if not video_url:
        return None
    return _source_video_item(video_url, "facebook")


def _instagram_story_fallback(url, opts=None):
    """Instagram story: page-JSON fallback (public stories whose page HTML
    preloads the media item). The item kind comes from the downloaded bytes
    so photo stories go out as photos, not mislabeled videos."""
    if not is_instagram_story(url):
        return None
    media_url = story_media_url(url)
    if not media_url:
        return None
    if ".m3u8" in media_url.lower():
        return _source_video_item(media_url, "instagram-story")
    blob, ctype = fetch_limited(media_url)
    kind = sniff_kind(blob) or media_kind(media_url, ctype)
    if kind == "document":
        return None
    ext = _ext(media_url)
    if kind == "animation" and blob[:6] in (b"GIF87a", b"GIF89a"):
        ext = "gif"
    elif ext not in PHOTO_EXT | VIDEO_EXT | AUDIO_EXT:
        ext = {"photo": "jpg", "video": "mp4", "animation": "mp4", "audio": "mp3"}.get(kind, "bin")
    return {"items": [media_item(kind, blob, f"instagram-story.{ext}")], "title": None}


def _items_from_media_urls(urls, label):
    """Download bare media URLs concurrently into pipeline items (kind from
    the actual bytes). Used by the Threads/Telegram scrapers."""
    def build(media_url):
        blob, ctype = fetch_limited(media_url)
        kind = sniff_kind(blob) or media_kind(media_url, ctype)
        if kind == "document":
            return None
        ext = _ext(media_url)
        if kind == "animation" and blob[:6] in (b"GIF87a", b"GIF89a"):
            ext = "gif"
        elif ext not in PHOTO_EXT | VIDEO_EXT | AUDIO_EXT:
            ext = {"photo": "jpg", "video": "mp4", "animation": "mp4", "audio": "mp3"}.get(kind, "bin")
        return media_item(kind, blob, f"{label}.{ext}")

    return _fetch_items_parallel(urls, build, label=label)


def _threads_fallback(url, opts=None):
    """Threads posts: cobalt/yt-dlp/gallery-dl have no Threads extractor;
    read the public page's embedded media JSON (threads_media.py)."""
    if not is_threads_url(url):
        return None
    urls = threads_media_urls(url)
    if not urls:
        return None
    items = _items_from_media_urls(urls[:MAX_CAROUSEL_ITEMS], "threads")
    return {"items": items, "title": None} if items else None


def _telegram_fallback(url, opts=None):
    """Public Telegram posts (t.me/s/...): media from the preview page."""
    if not is_telegram_post_url(url):
        return None
    urls = telegram_media_urls(url)
    if not urls:
        return None
    items = _items_from_media_urls(urls[:MAX_CAROUSEL_ITEMS], "telegram")
    return {"items": items, "title": None} if items else None


def _gallery_fallback(url, opts=None):
    """Bluesky/Tumblr/Reddit/Imgur/Mastodon posts: gallery-dl direct URLs,
    downloaded through the bounded pipeline like every other fallback."""
    if not gallery_kind(url):
        return None
    cookie_file = GALLERY_DL_COOKIE_FILE or YTDLP_COOKIE_FILE or None
    try:
        refs = download_gallery_refs(url, cookie_file=cookie_file, timeout=40)
    except Exception as e:
        log.info("gallery-dl fallback failed (%s)", type(e).__name__)
        return None

    def build(ref):
        blob, ctype = fetch_limited(ref["url"])
        kind = sniff_kind(blob) or media_kind(ref.get("name") or ref["url"], ctype)
        if kind == "document":
            return None
        ext = _ext(ref.get("name") or ref["url"])
        if kind == "animation" and blob[:6] in (b"GIF87a", b"GIF89a"):
            ext = "gif"
        elif ext not in PHOTO_EXT | VIDEO_EXT | AUDIO_EXT:
            ext = {"photo": "jpg", "video": "mp4", "animation": "mp4", "audio": "mp3"}.get(kind, "bin")
        return media_item(kind, blob, f"post.{ext}")

    items = _fetch_items_parallel(refs, build, label="gallery-dl item")
    return {"items": items, "title": None} if items else None


def _media_fallbacks(url):
    """Ordered, source-specific fallbacks for a URL (tried only when the
    primary yt-dlp extraction produced no files)."""
    if is_pinterest_url(url):
        return [_pinterest_video_fallback, _pinterest_photo]
    if is_x_url(url):
        return [_x_media_fallback, _x_gallery_fallback]
    if is_facebook_post(url):
        return [_facebook_photo_fallback, _facebook_video_fallback]
    if is_facebook_video(url):
        return [_facebook_video_fallback]
    if is_instagram_story(url):
        return [_instagram_story_fallback]
    if is_threads_url(url):
        return [_threads_fallback]
    if is_telegram_post_url(url):
        return [_telegram_fallback]
    if gallery_kind(url) in ("bluesky", "tumblr", "reddit", "imgur", "mastodon"):
        return [_gallery_fallback]
    return []


def _media_ytdlp_once(url, proxy):
    with ram_tempdir() as d:
        opts = {
            "quiet": True, "no_warnings": True, "noprogress": True,
            # One link = one post: a playlist URL must never download the
            # whole list (YouTube playlists are pre-collapsed to a single
            # video in _download_media_inner; carousels are multi_video
            # results and keep their MAX_CAROUSEL_ITEMS cap below).
            "noplaylist": True,
            "outtmpl": os.path.join(d, "%(autonumber)03d.%(ext)s"),
            # H.264 MP4 up to 720p plays everywhere in Telegram
            "format": ("bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/b[height<=720][ext=mp4]/"
                       "bv*[height<=720]+ba/b[height<=720]/b"),
            "merge_output_format": "mp4",
            "ffmpeg_location": _ffmpeg_exe() or "ffmpeg",
            "max_filesize": MAX_UPLOAD_BYTES,
            "playlistend": MAX_CAROUSEL_ITEMS,
            "match_filter": yt_dlp.utils.match_filter_func("!is_live & duration <=? 3600"),
            "socket_timeout": 20,
            "retries": 2,
            "js_runtimes": _js_runtimes(),
            # 8 parallel fragments: DASH/HLS posts arrive several times
            # faster than the old single-file-per-fragment pace.
            "concurrent_fragment_downloads": 8,
            "http_chunk_size": 4 * 1024 * 1024,
        }
        if proxy is not None:
            opts["proxy"] = proxy
            if proxy:
                opts.update({"socket_timeout": 12, "retries": 1, "hls_prefer_native": True,
                             "logger": _YTDLP_PROXY_LOGGER})
        if is_soundcloud_url(url):
            opts["format"] = 'bestaudio[format_id!*="preview"]'
        if is_instagram_post(url):
            # Photos are video-only formats in our adapter; no audio merge needed.
            opts["format"] = "best/bestvideo"
        if is_x_url(url):
            # X offers both direct MP4 and m3u8 HLS variants; pick the best
            # bitrate within the Telegram-friendly 720p cap (x_format_sort
            # prefers real bitrate and direct HTTP over HLS).
            opts["format"] = x_format()
            opts["format_sort"] = x_format_sort()
        if is_facebook_post(url):
            # Facebook extractor is video-only in yt-dlp; photos/albums are
            # handled via the gallery-dl fallback below.
            opts["format"] = "bv*[height<=720][ext=mp4]/b[height<=720][ext=mp4]/b"
        info, primary_error = {}, None

        def _attempt(o):
            with yt_dlp.YoutubeDL(o) as ydl:
                if is_instagram_post(url):
                    ydl.add_info_extractor(InstagramMediaIE(ydl))
                    return ydl.extract_info(url, download=True, ie_key=InstagramMediaIE.ie_key()) or {}
                return ydl.extract_info(url, download=True) or {}

        with ytdlp_options_for_url(url, opts) as cookie_opts:
            try:
                info = _attempt(cookie_opts)
            except Exception as e:
                # Keep going: source-specific fallbacks below often succeed
                # where the generic extractor fails (fake 404s, photo posts…).
                primary_error = e
                log.info("yt-dlp failed for %s (%s); trying source fallbacks",
                         url, type(e).__name__)
                # A configured cookie jar can itself break extraction when the
                # platform rejects the session: Instagram serves the login page
                # with HTTP 200 ("Failed to parse JSON") and TikTok 403s when
                # the cookie's browser User-Agent differs from yt-dlp's.
                # Public content usually works signed-out — retry once without
                # cookies before the source fallbacks.
                if "cookiefile" in cookie_opts and not is_soundcloud_url(url):
                    try:
                        info = _attempt({k: v for k, v in cookie_opts.items()
                                         if k != "cookiefile"})
                        primary_error = None
                    except Exception:
                        pass
            files = sorted(f for f in glob.glob(os.path.join(d, "*"))
                           if not f.endswith((".part", ".ytdl", ".json", ".temp"))
                           and not re.search(r"\.f[\w-]+\.[^.]+$", f))
            source_timeouts = 0
            if not files:
                for fallback in _media_fallbacks(url):
                    try:
                        result = _run_source(fallback, url, cookie_opts)
                    except TooBigError:
                        raise
                    except _SourceTimeout:
                        source_timeouts += 1
                        continue
                    except MediaError as e:
                        log.info("source fallback %s: %s",
                                 getattr(fallback, "__name__", fallback), e.key)
                        continue
                    except Exception as e:
                        log.info("source fallback %s failed (%s)",
                                 getattr(fallback, "__name__", fallback), type(e).__name__)
                        continue
                    if result and result.get("items"):
                        return result
        if files:
            # Photos and videos yt-dlp wrote are read back in parallel, in
            # the original (sorted) order.
            def read_item(path):
                if os.path.getsize(path) > MAX_UPLOAD_BYTES:
                    return None
                with open(path, "rb") as f:
                    data = f.read()
                # sniff the bytes (a GIF yt-dlp named .mp4 must still go
                # out as an animation, not a broken "video")
                return media_item(sniff_kind(data) or media_kind(path), data, os.path.basename(path))
            items = [i for i in ITEM_POOL.map(read_item, files) if i]
            if items:
                return {"items": items, "title": strip_emojis(info.get("title")) or None}
            raise TooBigError()
        if primary_error is not None:
            if is_instagram_story(url) and (
                    not YTDLP_COOKIE_FILE or
                    any(word in str(primary_error).lower()
                        for word in ("login", "log in", "sign in", "cookie"))):
                # Stories are almost always login-gated — say exactly that
                # instead of a generic download error.
                raise MediaError("err_story_login") from primary_error
            if source_timeouts and _is_timeout_error(primary_error):
                # every fallback hit its per-source budget and the primary error
                # was itself a timeout — tell the user exactly that
                raise MediaError("err_timeout") from primary_error
            raise primary_error
        formats = info.get("requested_formats") or [info]
        size = sum((f.get("filesize") or f.get("filesize_approx") or 0) for f in formats)
        if size > MAX_UPLOAD_BYTES:
            raise TooBigError()
        if source_timeouts:
            raise MediaError("err_timeout")
        raise MediaError("err_download")


DIRECT_MEDIA_EXT = VIDEO_EXT | PHOTO_EXT | AUDIO_EXT | {"gif", "webp", "m3u8"}


def _direct_media_ext(url):
    """File extension when the URL itself points at a media file, else ''."""
    ext = _ext(urlparse(url).path)
    return ext if ext in DIRECT_MEDIA_EXT else ""


def _media_direct(url):
    """The link IS the media (direct .mp4/.jpg/.gif/.mp3 file, or an .m3u8
    stream): fetch it immediately — no cobalt round-trip, no extractor
    guessing. Returns the download_media result, or None to let the normal
    cobalt → yt-dlp chain handle the URL. TooBigError propagates (the user
    pasted an oversized direct file; that is the correct answer)."""
    ext = _direct_media_ext(url)
    if not ext:
        return None
    if ext == "m3u8":
        return _source_video_item(url, "direct")
    try:
        blob, ctype = fetch_limited(url)
    except TooBigError:
        raise
    except Exception as e:
        log.info("direct media fetch failed (%s); falling back", type(e).__name__)
        return None
    kind = sniff_kind(blob) or media_kind(url, ctype)
    if kind == "document":
        return None
    return {"items": [media_item(kind, blob, "direct." + ext)], "title": None}


def _youtube_path_video_id(url):
    """youtu.be/<id> short links carry the video id in the path, not ?v=."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in ("youtu.be", "www.youtu.be"):
        return parsed.path.strip("/").split("/")[0] or None
    return None


def _strip_youtube_playlist_params(url):
    """watch?v=X&list=Y&index=N → watch?v=X (one video, not the playlist)."""
    if not is_youtube_url(url):
        return url
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query))
    if "v" not in params and not _youtube_path_video_id(url):
        return url
    params.pop("list", None)
    params.pop("index", None)
    query = "&".join(f"{k}={quote_plus(v)}" for k, v in params.items())
    return parsed._replace(query=query).geturl()


def _youtube_first_video_url(url):
    """Bare playlist URL (list=…, no v=) → its first video's watch URL.

    Cobalt already returns a playlist's first video; this is the yt-dlp
    path equivalent so a pasted playlist link downloads ONE video, never
    the whole list. Returns None when resolution fails (caller keeps the
    original URL)."""
    cached = cache_get("ytfirst:" + url, ttl=MEDIA_TTL)
    if cached:
        return cached
    try:
        opts = {**_youtube_options(), "extract_flat": "in_playlist", "playlistend": 1}
        with ytdlp_options_for_url(url, opts) as cookie_opts:
            with yt_dlp.YoutubeDL(cookie_opts) as ydl:
                info = ydl.extract_info(url, download=False) or {}
        for entry in info.get("entries") or []:
            vid = entry.get("id")
            if vid:
                watch = f"https://www.youtube.com/watch?v={vid}"
                cache_set("ytfirst:" + url, watch)
                return watch
    except Exception as e:
        log.info("playlist first-video resolution failed (%s)", type(e).__name__)
    return None


def _normalize_media_url(url):
    """One link = one post. YouTube playlist links collapse to a single
    video (the ?v= one, or the playlist's first) before any downloader
    sees them — cobalt, yt-dlp and direct fetch all get the same URL."""
    if is_youtube_url(url):
        query = parse_qsl(urlparse(url).query, keep_blank_values=True)
        keys = {k for k, _ in query}
        if "v" in keys or _youtube_path_video_id(url):
            return _strip_youtube_playlist_params(url)
        if "list" in keys:
            return _youtube_first_video_url(url) or url
    return url


def download_media(url):
    """Download a post. Returns {"items": [{"kind", "data", "name"}], "title"}."""
    _bot_status.add_request()
    _bot_status.active_job_inc()
    try:
        result = _download_media_inner(url)
        _bot_status.add_media_download()
        return result
    finally:
        _bot_status.active_job_dec()


def _download_media_inner(url):
    url = _normalize_media_url(url)
    # 1) the link itself is the media file → send it right away
    direct = _media_direct(url)
    if direct:
        return direct
    cobalt_error = None
    if COBALT_API_URL:
        try:
            return _media_cobalt(url)
        except TooBigError:
            raise
        except Exception as e:
            log.warning("cobalt failed for %s: %s", url, e)
            cobalt_error = e
    try:
        return _media_ytdlp(url)
    except MediaError:
        raise
    except Exception as e:
        log.warning("yt-dlp failed for %s: %s", url, e)
        mapped = _ytdlp_error(e)
        if mapped and mapped.key in ("err_drm", "err_region"):
            raise mapped from e
        if isinstance(cobalt_error, MediaError):
            raise cobalt_error from e
        raise mapped or MediaError("err_download") from e


def to_mp3(data):
    """Extract the soundtrack of any audio/video file as MP3 (in RAM)."""
    with ram_tempdir() as d:
        src, dst = os.path.join(d, "input"), os.path.join(d, "audio.mp3")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run([_ffmpeg_exe() or "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2",
                        "-c:a", "libmp3lame", "-b:a", "192k", dst], check=True, capture_output=True)
        with open(dst, "rb") as f:
            return f.read()


def _audio_cobalt(url):
    # Cobalt accepts 256 or 128 kbps, but not 192; proxy YouTube media on the
    # same host that obtained the signed stream URL and prefer its
    # higher-quality YouTube audio when available (youtubeBetterAudio).
    extra = {"alwaysProxy": True, "youtubeBetterAudio": True} if is_youtube_url(url) else {}
    data = cobalt_request(url, downloadMode="audio", audioFormat="mp3", audioBitrate="256",
                          tiktokFullAudio=True, **extra)
    if data.get("status") in ("tunnel", "redirect"):
        return fetch_limited(data["url"])[0]
    if data.get("status") == "local-processing":
        tunnels = [u for u in data.get("tunnel") or [] if u]
        if tunnels:
            return fetch_limited(tunnels[0])[0]
    if data.get("status") == "picker" and data.get("audio"):
        return fetch_limited(data["audio"])[0]
    raise MediaError("err_audio")


def download_media_audio(url):
    """Only the sound of a post, as MP3 bytes."""
    if COBALT_API_URL:
        try:
            return _audio_cobalt(url)
        except Exception as e:
            log.warning("cobalt audio failed for %s: %s", url, e)
    try:
        return _with_youtube_proxy(url, lambda proxy: _media_audio_ytdlp_once(url, proxy))
    except MediaError:
        raise
    except Exception as e:
        raise _ytdlp_error(e) or MediaError("err_audio") from e


def _media_audio_ytdlp_once(url, proxy):
    with ram_tempdir() as d:
        opts = {
            "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "outtmpl": os.path.join(d, "audio.%(ext)s"), "format": "bestaudio/best",
            "max_filesize": MAX_UPLOAD_BYTES, "socket_timeout": 20,
            "js_runtimes": _js_runtimes(),
            "ffmpeg_location": _ffmpeg_exe() or "ffmpeg",
        }
        if proxy is not None:
            opts["proxy"] = proxy
            if proxy:
                opts.update({"socket_timeout": 12, "retries": 1, "hls_prefer_native": True,
                             "logger": _YTDLP_PROXY_LOGGER})
        if is_soundcloud_url(url):
            opts["format"] = 'bestaudio[format_id!*="preview"]'
        with ytdlp_options_for_url(url, opts) as cookie_opts:
            with yt_dlp.YoutubeDL(cookie_opts) as ydl:
                info = ydl.extract_info(url, download=True) or {}
        files = sorted(f for f in glob.glob(os.path.join(d, "audio.*"))
                       if not f.endswith((".part", ".ytdl", ".json", ".temp")))
        if not files:
            size = info.get("filesize") or info.get("filesize_approx") or 0
            if size > MAX_UPLOAD_BYTES:
                raise TooBigError()
            raise MediaError("err_audio")
        if os.path.getsize(files[0]) > MAX_UPLOAD_BYTES:
            raise TooBigError()
        with open(files[0], "rb") as f:
            data = f.read()
    return data if files[0].endswith(".mp3") else to_mp3(data)


# ==========================================
# AUDIO + ZeroGPU PRE-PROCESSING
# ==========================================


def decode_audio(path):
    """Decode any audio/video file to mono 16 kHz float32 samples with ffmpeg."""
    cmd = [
        _ffmpeg_exe() or "ffmpeg", "-nostdin", "-v", "error", "-i", path, "-t", str(MAX_INPUT_SECONDS),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1",
    ]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32).copy()


def _enhance(samples, device):
    """Remove DC offset, keep the loudest window and peak-normalize it."""
    x = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).to(device)
    x = x - x.mean()

    win = RECOGNITION_WINDOW_SECONDS * SAMPLE_RATE
    if x.numel() > win:
        hop = SAMPLE_RATE // 2
        energy = x.double().pow(2)
        csum = torch.cat([torch.zeros(1, dtype=energy.dtype, device=device), energy.cumsum(0)])
        window_energy = csum[win::hop] - csum[:-win:hop]
        start = int(window_energy.argmax().item()) * hop
        x = x[start:start + win]

    peak = x.abs().max().clamp(min=1e-6)
    x = x / peak * 0.95
    return x.float().cpu().numpy()


@spaces.GPU(duration=20)
def enhance_on_gpu(samples):
    return _enhance(samples, "cuda")


def _enhance_cpu(samples):
    """Same as `_enhance` with numpy — takes a few milliseconds, no GPU queue."""
    x = np.asarray(samples, dtype=np.float32)
    x = x - x.mean()
    win = RECOGNITION_WINDOW_SECONDS * SAMPLE_RATE
    if x.size > win:
        hop = SAMPLE_RATE // 2
        csum = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])
        start = int(np.argmax(csum[win::hop] - csum[:-win:hop])) * hop
        x = x[start:start + win]
    peak = max(float(np.abs(x).max()), 1e-6)
    return (x / peak * 0.95).astype(np.float32)


def enhance(samples, use_gpu=True):
    if use_gpu and torch is not None:
        try:
            return enhance_on_gpu(samples)
        except Exception as e:  # ZeroGPU quota / queue issues -> CPU fallback
            log.warning("GPU pre-processing failed (%s), using CPU", e)
    return _enhance_cpu(samples)


def to_wav_bytes(samples):
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class _AsyncRunner:
    """One asyncio event loop in a daemon thread.

    Creating a fresh loop per recognition (asyncio.run) left unclosed loops
    behind, which is what produced the repeated
    "Exception ignored in BaseEventLoop.__del__: Invalid file descriptor"
    noise in the logs. A single long-lived loop also avoids the per-call
    loop setup cost.
    """

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="shazam-loop", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    def run(self, coro, timeout=90):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    def close(self):
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2)


_ASYNC = _AsyncRunner()


async def _shazam(wav):
    async with Shazam() as shazam:
        return await shazam.recognize(wav)


def _shazam_recognize(wav):
    """Recognize on the shared loop, with one retry (Shazam occasionally times out)."""
    return with_retry(lambda: _ASYNC.run(_shazam(wav), timeout=90),
                      attempts=2, base_delay=1.0, retry_exceptions=(Exception,),
                      log_ctx="shazam recognize")


MUSICBRAINZ_HEADERS = {"User-Agent": "Musics Telegram bot (https://github.com/ahmadjon09/Musics); contact: none"}


def isrc_lookup(isrc):
    """Resolve an ISRC to (artist, title) via the free MusicBrainz API (no key)."""
    if not isrc:
        return None
    try:
        r = web.get("https://musicbrainz.org/ws/2/recording/",
                    params={"query": f"isrc:{isrc}", "fmt": "json", "limit": 3},
                    headers=MUSICBRAINZ_HEADERS, timeout=(8, 15))
        if not r.ok:
            return None
        for recording in r.json().get("recordings") or []:
            title = recording.get("title")
            credit = (recording.get("artist-credit") or [{}])[0]
            artist = credit.get("name") if isinstance(credit, dict) else None
            if title and artist:
                return strip_emojis(artist), strip_emojis(title)
    except Exception as e:
        log.info("ISRC lookup failed (%s)", type(e).__name__)
    return None


def recognition_queries(result):
    """Ordered fallback search queries built from Shazam metadata (Artist, Title, ISRC)."""
    queries = []
    artist, title = result.get("artist") or "", result.get("title") or ""
    if artist and title:
        queries.append(f"{artist} {title}")
    if title:
        queries.append(title)
    hit = isrc_lookup(result.get("isrc"))
    if hit:
        queries.append(f"{hit[0]} {hit[1]}")
    if artist:
        queries.append(artist)  # last resort: search by artist name alone
    seen = set()
    return [q for q in queries if q and not (q.lower() in seen or seen.add(q.lower()))]


def search_by_recognition(result, limit=15):
    """Fallback chain: try each metadata query until one yields downloadable
    tracks. Returns (query, tracks); (None, []) if every query fails — this is
    what fixes 'Shazam found the song but no file could be found afterwards'."""
    for query in recognition_queries(result):
        try:
            tracks = search_tracks(query, limit=limit)
        except Exception as e:
            log.info("recognition search %r failed (%s)", query, type(e).__name__)
            continue
        if tracks:
            return query, tracks
    return None, []


def identify(path, use_gpu=True):
    """Return {"title", "artist", "url", "cover", "isrc", ...} or None if nothing matched."""
    samples = decode_audio(path)
    if samples.size < SAMPLE_RATE * 2:
        raise ValueError("Audio is too short (need at least 2 seconds).")
    samples = enhance(samples, use_gpu)
    result = _shazam_recognize(to_wav_bytes(samples))
    track = result.get("track")
    if not track:
        return None
    meta = {m.get("title"): m.get("text") for sec in track.get("sections") or []
            for m in sec.get("metadata") or [] if m.get("title")}
    isrc = track.get("isrc") or meta.get("ISRC") or None
    if isinstance(isrc, str):
        isrc = isrc.strip() or None
    return {
        "title": strip_emojis(track.get("title")) or "Unknown title",
        "artist": strip_emojis(track.get("subtitle")) or "Unknown artist",
        "url": track.get("url"),
        "cover": (track.get("images") or {}).get("coverarthq") or (track.get("images") or {}).get("coverart"),
        "album": strip_emojis(meta.get("Album")) or None,
        "released": strip_emojis(meta.get("Released")) or None,
        "genre": strip_emojis((track.get("genres") or {}).get("primary")) or None,
        "isrc": isrc,
    }


# ==========================================
# TELEGRAM BOT
# ==========================================

if TELEGRAM_API_URL:
    apihelper.API_URL = TELEGRAM_API_URL + "/bot{0}/{1}"
    apihelper.FILE_URL = TELEGRAM_API_URL + "/file/bot{0}/{1}"

# Optional private channel/group (bot is admin) used to upload tracks for inline mode.
# Without it the file is uploaded to the user's own chat with the bot and deleted right away.
STORAGE_CHAT_ID = os.getenv("STORAGE_CHAT_ID", "").strip() or None

class _LogExceptions(telebot.ExceptionHandler):
    def handle(self, exception):
        result = getattr(exception, "result_json", None)
        if isinstance(result, dict) and result.get("error_code") == 409:
            # Another getUpdates consumer (old replica / second process) owns
            # the bot right now. Return False so the polling loop STOPS instead
            # of retrying Telegram every 0.25 s and spamming the log; run_bot
            # sees _POLL_CONFLICT, closes all connections and backs off.
            _POLL_CONFLICT.set()
            log.warning("Telegram 409 Conflict: another getUpdates instance is running — "
                        "stopping this poller for a clean restart")
            return False
        _bot_status.add_error(type(exception).__name__)
        log.error("handler error", exc_info=exception)
        return True


# Set by _LogExceptions.handle(409): the poller was stopped because a second
# getUpdates instance is running. run_bot checks and clears it after polling.
_POLL_CONFLICT = threading.Event()


# The bot handling the CURRENT update. Webhook dispatch for extra bots sets
# it (in the dispatch thread) so every shared helper below — send_track,
# handle_link, effects, ... — answers through the right bot's token while
# the main bot keeps long-polling on the default.
_current_bot = contextvars.ContextVar("musics_current_bot", default=None)
_INST_USERNAMES = {}  # id(TeleBot instance) -> username (no @), for t.me links


class _BotProxy:
    """Stand-in for the global `bot`: forwards to the instance set in
    `_current_bot` (extra webhook bots), else the main bot. Tests patch
    `app.bot` wholesale, which replaces this proxy entirely."""

    def _target(self):
        return _current_bot.get() or _MAIN_BOT

    def __getattr__(self, name):
        target = self._target()
        if target is None:
            raise AttributeError(name)
        return getattr(target, name)

    def __setattr__(self, name, value):
        target = self._target()
        if target is None:
            raise AttributeError(name)
        setattr(target, name, value)

    def __bool__(self):
        return self._target() is not None


_MAIN_BOT = (telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", num_threads=16, exception_handler=_LogExceptions())
             if BOT_TOKEN else None)
bot = _BotProxy()
_MAIN_BOT_ID = None
bot_status = "⚠️ `BOT_TOKEN` secret is not set — Telegram bot is disabled."
BOT_USERNAME = ""


def _current_username():
    """Username of the bot handling this update (for t.me start links)."""
    inst = _current_bot.get() or _MAIN_BOT
    if inst is not None:
        name = _INST_USERNAMES.get(id(inst))
        if name:
            return name
    return BOT_USERNAME

# --- Telegram API resilience -------------------------------------------------
# The old defaults (30 s read timeout, RETRY_ON_ERROR=False) are exactly what
# produced the repeated "ReadTimeout ... api.telegram.org" handler errors in the
# logs: every answerCallbackQuery/answerInlineQuery that exceeded 30 s crashed
# its worker thread and left the user's client on "query too old". Tighten the
# timeouts and switch on pyTelegramBotAPI's built-in retry loop (engine 1 retries
# on HTTPError/ConnectionError/Timeout, which covers ReadTimeout). Long polling
# keeps its own longer timeout via the long_polling_timeout parameter.
apihelper.READ_TIMEOUT = int(os.getenv("TG_READ_TIMEOUT", "25"))
apihelper.CONNECT_TIMEOUT = 10
apihelper.RETRY_ON_ERROR = True
apihelper.RETRY_ENGINE = 1
apihelper.MAX_RETRIES = 3
apihelper.RETRY_TIMEOUT = 1


def safe_answer_callback(call, text=None, show_alert=False):
    """Always attempt answerCallbackQuery (with retry), never raise: an unanswered
    query shows 'query too old' in the user's client and used to spam the logs."""
    if not bot or call is None:
        return
    try:
        with_retry(lambda: bot.answer_callback_query(call.id, text, show_alert=show_alert),
                   attempts=3, log_ctx="answerCallbackQuery")
    except Exception as e:
        log.info("answerCallbackQuery gave up (%s)", type(e).__name__)


def safe_answer_inline(query, results, **kwargs):
    """answerInlineQuery with retry — the inline handler hit read timeouts here."""
    if not bot or query is None:
        return
    try:
        with_retry(lambda: bot.answer_inline_query(query.id, results, **kwargs),
                   attempts=3, log_ctx="answerInlineQuery")
    except Exception as e:
        log.info("answerInlineQuery gave up (%s)", type(e).__name__)


def guarded(handler):
    """Wrap a handler so no exception ever escapes into the worker thread pool;
    a failed callback query is still answered so the client stops loading."""
    @functools.wraps(handler)
    def wrapper(update):
        try:
            return handler(update)
        except Exception:
            log.exception("handler error")
            if isinstance(update, types.CallbackQuery):
                safe_answer_callback(update)
            return None
    return wrapper

# Telegram message effects (private chats only)
EFFECT_FIRE = "5104841245755180586"
EFFECT_PARTY = "5046509860389126442"

NO_PREVIEW = types.LinkPreviewOptions(is_disabled=True)

# results message (chat_id, message_id) -> {"tracks", "header"}
_sessions = OrderedDict()
_sessions_lock = threading.Lock()


def _remember(chat_id, message_id, tracks, header=""):
    with _sessions_lock:
        _sessions[(chat_id, message_id)] = {"tracks": tracks, "header": header}
        while len(_sessions) > 500:
            _sessions.popitem(last=False)


def _recall(chat_id, message_id):
    with _sessions_lock:
        return _sessions.get((chat_id, message_id))


# ---------- small helpers ----------

def esc(text):
    # Dynamic text comes from users/providers; the bot's own UI emoji stay intact.
    return html.escape(strip_emojis(text))


def shorten(text, limit=42):
    text = strip_emojis(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def safe_filename(name):
    name = strip_emojis(name)
    return re.sub(r'[\\/:*?"<>|]+', " ", name).strip()[:100] or "audio"


def audio_caption(track=None):
    # The source is intentionally hidden; the caption only carries the bot's name.
    return f"@{BOT_USERNAME}" if BOT_USERNAME else None


def is_private(chat_id):
    return isinstance(chat_id, int) and chat_id > 0


def with_effect(send, chat_id, *args, effect=None, **kwargs):
    """Send with a message effect in private chats; silently retry without it if Telegram refuses."""
    if effect and is_private(chat_id):
        try:
            return send(chat_id, *args, message_effect_id=effect, **kwargs)
        except apihelper.ApiTelegramException as e:
            log.info("message effect rejected: %s", e)
    return send(chat_id, *args, **kwargs)


def react(chat_id, message_id, emoji):
    try:
        bot.set_message_reaction(chat_id, message_id, [types.ReactionTypeEmoji(emoji)] if emoji else [])
    except Exception:
        pass  # reactions can be disabled in a chat


@contextmanager
def chat_action(chat_id, action):
    """Show 'sending file…' / 'typing…' in the chat while work is running."""
    done = threading.Event()

    def loop():
        while not done.is_set():
            try:
                bot.send_chat_action(chat_id, action)
            except Exception:
                pass
            done.wait(4.5)

    threading.Thread(target=loop, daemon=True).start()
    try:
        yield
    finally:
        done.set()


def _edit_text(chat_id, message_id, html, reply_markup=None):
    """Edit a text message. Classic HTML parse mode: raw \n line breaks are preserved,
    which is what the track list and captions are built from.

    Rich messages (Bot API 10.1) are deliberately NOT used here — they render structured
    blocks and collapse a newline-joined list into one run-on paragraph.
    """
    try:
        bot.edit_message_text(html, chat_id, message_id,
                              reply_markup=reply_markup, link_preview_options=NO_PREVIEW)
        return True
    except apihelper.ApiTelegramException as e:
        if "message is not modified" in str(e):
            return True
        log.info("text edit failed (%s)", type(e).__name__)
        return False
    except Exception as e:
        log.info("text edit failed (%s)", type(e).__name__)
        return False


class LoadingMessage:
    """A standalone emoji (🔍 searching / ⌛ downloading) that is EDITED IN PLACE with the final
    result — the user never sees a "delete + re-send" flicker and the message keeps its position.

    `.edit_text(html, reply_markup=None)` edits a text message in place. Classic HTML only —
    raw newlines are preserved, which the track list is built from.
    `.edit_media(media, reply_markup=None)` turns it into the final media message.
    `.delete()` is only for failures where the content itself failed to send.
    """

    def __init__(self, chat_id, message_id):
        self.chat_id = chat_id
        self.message_id = message_id

    def __bool__(self):
        return bool(self.message_id)

    def edit_text(self, html, reply_markup=None):
        return _edit_text(self.chat_id, self.message_id, html, reply_markup)

    def edit_media(self, media, reply_markup=None):
        """Turn the loading message into the final media message. Returns the edited Message or None."""
        try:
            return bot.edit_message_media(media, chat_id=self.chat_id,
                                          message_id=self.message_id, reply_markup=reply_markup)
        except Exception as e:
            log.info("loading media edit failed (%s)", type(e).__name__)
            return None

    def delete(self):
        try:
            bot.delete_message(self.chat_id, self.message_id)
        except Exception:
            pass


def loading_message(chat_id, emoji, reply_to=None):
    """Send a standalone emoji that the caller edits in place and never deletes."""
    try:
        msg = bot.send_message(chat_id, emoji, disable_notification=True,
                               reply_parameters=reply_params(reply_to) if reply_to else None)
        return LoadingMessage(chat_id, msg.message_id)
    except Exception:
        return None


def reply_params(message_id):
    return types.ReplyParameters(message_id, allow_sending_without_reply=True) if message_id else None


def start_link(payload):
    return f"https://t.me/{_current_username()}?start={payload}"


# ---------- language ----------

def detect_lang(user):
    """The user's Telegram app language if the bot speaks it, else None."""
    code = (getattr(user, "language_code", None) or "").lower().split("-")[0]
    return code if code in LANGS else None


def saved_lang(user_id):
    return cache_get(f"lang:{user_id}", ttl=None)


def user_lang(user):
    if user is None:
        return "en"
    return saved_lang(user.id) or detect_lang(user) or "en"


def localized(handler):
    """Run a handler in the language of the user who sent the update."""
    @functools.wraps(handler)
    def wrapper(update):
        set_lang(user_lang(getattr(update, "from_user", None)))
        return handler(update)
    return wrapper


def language_keyboard(selected=None):
    kb = types.InlineKeyboardMarkup()
    kb.row(*[types.InlineKeyboardButton(("✓ " if code == selected else "") + name, callback_data=f"lang:{code}")
             for code, name in LANGS.items()])
    return kb


def send_language_picker(chat_id, user):
    bot.send_message(chat_id, t("choose_lang"), reply_markup=language_keyboard(saved_lang(user.id)))


# ---------- keyboards ----------

class SwitchInlineButton(types.InlineKeyboardButton):
    """Inline-switch button that keeps an empty query.

    telebot drops `switch_inline_query=""` when serialising, which turns the button into a
    plain text button and Telegram rejects the whole message
    ("Text buttons are not allowed in the inline keyboard").
    """

    def __init__(self, text, query="", current_chat=False):
        super().__init__(text)
        self._switch_field = "switch_inline_query_current_chat" if current_chat else "switch_inline_query"
        self._switch_query = query

    def to_dict(self):
        data = super().to_dict()
        data[self._switch_field] = self._switch_query
        return data


def audio_keyboard(track, inline=False, fx_cache_id=None):
    """Buttons under every audio: Lyrics · Similar · Share (+ effect buttons
    Slow/Nightcore/Bass on the delivered file when `fx_cache_id` is given)."""
    kb = types.InlineKeyboardMarkup()
    tid = track.get("id")
    share = SwitchInlineButton(t("btn_share"), f"{track['artist']} {track['title']}"[:200])
    if inline:
        # Inline messages live in other chats, so these open the bot instead.
        row = [types.InlineKeyboardButton(t("btn_lyrics"), url=start_link(f"ly_{tid}"))]
        if tid:
            row.append(types.InlineKeyboardButton(t("btn_similar"), url=start_link(f"sim_{tid}")))
        kb.row(*row)
    else:
        row = [types.InlineKeyboardButton(t("btn_lyrics"), callback_data="ly")]
        if tid:
            row.append(types.InlineKeyboardButton(t("btn_similar"), callback_data=f"sim:{tid}"))
        kb.row(*row)
    kb.row(share)
    if fx_cache_id and not inline:
        kb.row(*_fx_row(fx_cache_id))
    return kb


def results_page(tracks, page, header=""):
    pages = max(1, -(-len(tracks) // TRACKS_PER_PAGE))
    page = min(max(page, 1), pages)
    start = (page - 1) * TRACKS_PER_PAGE
    lines = [header.rstrip(), f"<i>{tracks_count(len(tracks))}</i>", ""]
    for i, tr in enumerate(tracks[start:start + TRACKS_PER_PAGE], start + 1):
        # plain number; the duration is <code> so it can be copied with a tap
        source = " · <i>YouTube</i>" if tr.get("source") == "youtube" else ""
        lines.append(
            f"{i}. <b>{esc(shorten(tr['title']))}</b> — {esc(shorten(tr['artist'], 28))}"
            f"  <code>{format_duration(tr['duration'])}</code>{source}"
        )

    kb = types.InlineKeyboardMarkup()
    numbers = [
        types.InlineKeyboardButton(str(i), callback_data=f"dl:{i - 1}")
        for i in range(start + 1, min(start + TRACKS_PER_PAGE, len(tracks)) + 1)
    ]
    for row in range(0, len(numbers), 5):
        kb.row(*numbers[row:row + 5])
    if pages > 1:
        nav = []
        if page > 1:
            nav.append(types.InlineKeyboardButton("‹", callback_data=f"pg:{page - 1}"))
        nav.append(types.InlineKeyboardButton(f"{page} / {pages}", callback_data="noop"))
        if page < pages:
            nav.append(types.InlineKeyboardButton("›", callback_data=f"pg:{page + 1}"))
        kb.row(*nav)
    return "\n".join(lines), kb


def _remember_results(chat_id, message_id, tracks, header):
    try:
        _remember(chat_id, message_id, tracks, header)
    except Exception:
        pass


def deliver_results(chat_id, tracks, header, effect=None, empty_text="", loading=None,
                    reply_parameters=None):
    """Show the track list — edits the loading message in place when given, else sends new."""
    if not tracks:
        empty = empty_text or t("nothing_found")
        if loading:
            if loading.edit_text(empty):
                return
        try:
            bot.send_message(chat_id, empty, reply_parameters=reply_parameters,
                             link_preview_options=NO_PREVIEW)
        except Exception as e:
            log.info("empty results send failed (%s)", type(e).__name__)
        return
    text, kb = results_page(tracks, 1, header)
    if loading:
        if loading.edit_text(text, kb):
            _remember_results(chat_id, loading.message_id, tracks, header)
            return
        log.info("results in-place edit failed, sending a new message")
    try:
        msg = with_effect(bot.send_message, chat_id, text, reply_markup=kb,
                          reply_parameters=reply_parameters,
                          link_preview_options=NO_PREVIEW, effect=effect)
        if msg and getattr(msg, "message_id", None):
            _remember_results(chat_id, msg.message_id, tracks, header)
    except Exception as e:
        log.info("results send failed (%s)", type(e).__name__)


def send_results(chat_id, tracks, header, effect=None, empty_text="", loading=None):
    return deliver_results(chat_id, tracks, header, effect=effect, empty_text=empty_text,
                            loading=loading)


def _await_search(job, chat_id, draft_id, private):
    """Await a background track search, keeping the ephemeral rich draft fresh while waiting.

    Enforces the same 60 s ceiling as before, refreshing the draft every DRAFT_REFRESH_SECONDS.
    Raises TimeoutError when the ceiling is exceeded.
    """
    deadline = time.monotonic() + SEARCH_JOB_TIMEOUT_SECONDS
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("search job timed out")
        try:
            return (job.result(timeout=min(DRAFT_REFRESH_SECONDS, remaining)) or (None, []))[1] or []
        except TimeoutError:
            if draft_id and private:
                stream_draft(chat_id, draft_id, esc(t("draft_searching")))


def send_search(chat_id, query, header=None, effect=None, search_job=None, pre_tracks=None,
                loading=None, no_loading=False, draft_id=None):
    """Search for tracks and deliver the list.

    `search_job` / `pre_tracks` make the search part happen in parallel with earlier work
    (e.g. the recognition card) — the job is awaited only here, at delivery time.
    `loading` is the standalone 🔍 message that is edited into the results;
    `no_loading=True` (used when a rich draft is streaming progress) disables the emoji.
    `draft_id` streams animated rich-message drafts for the search phase in private
    chats (the recognition flow); in groups/channels nothing is streamed.
    """
    header = header or f"🎧 <b>{esc(query)}</b>"
    if loading is None and not no_loading:
        loading = loading_message(chat_id, "🔍")
    private = is_private(chat_id)
    try:
        with chat_action(chat_id, "typing"):
            if draft_id and private:
                # The search phase has begun — kick off the draft and refresh it while waiting.
                stream_draft(chat_id, draft_id, esc(t("draft_searching")))
            if pre_tracks is not None:
                tracks = pre_tracks
            elif search_job is not None:
                tracks = _await_search(search_job, chat_id, draft_id, private)
            else:
                tracks = search_tracks(query)
    except Exception:
        log.exception("search failed")
        if loading and loading.edit_text(t("search_failed")):
            return
        try:
            bot.send_message(chat_id, t("search_failed"))
        except Exception:
            pass
        return
    deliver_results(chat_id, tracks, header, effect=effect,
                    empty_text=t("nothing_found", q=esc(query)), loading=loading)


def send_similar(chat_id, track_id):
    loading = loading_message(chat_id, "🔍")
    try:
        with chat_action(chat_id, "typing"):
            base = get_track(track_id)
            tracks = related_tracks(track_id)
    except Exception:
        log.exception("related failed")
        if loading and loading.edit_text(t("similar_failed")):
            return
        try:
            bot.send_message(chat_id, t("similar_failed"))
        except Exception:
            pass
        return
    header = t("similar_header", title=esc(base["title"]), artist=esc(base["artist"]))
    deliver_results(chat_id, tracks, header, empty_text=t("similar_none"), loading=loading)


def send_lyrics(chat_id, artist="", title="", query="", reply_to=None):
    loading = loading_message(chat_id, "🔍", reply_to)
    try:
        with chat_action(chat_id, "typing"):
            found = fetch_lyrics(artist, title, query)
    except Exception:
        log.exception("lyrics failed")
        found = None
    if not found:
        if loading and loading.edit_text(t("lyrics_none")):
            return
        try:
            bot.send_message(chat_id, t("lyrics_none"),
                             reply_parameters=reply_params(reply_to))
        except Exception:
            pass
        return
    lyrics, artist, title = found
    head = f"📝 <b>{esc(title)}</b> — {esc(artist)}\n"
    body = esc(lyrics)
    if len(body) > 3900 - len(head):
        body = body[: 3900 - len(head)].rsplit("\n", 1)[0] + "\n…"
    html = f"{head}<blockquote expandable>{body}</blockquote>"
    if loading:
        if loading.edit_text(html):
            return
    try:
        bot.send_message(chat_id, html, reply_parameters=reply_params(reply_to))
    except Exception as e:
        log.info("lyrics send failed (%s)", type(e).__name__)


# ---------- sending audio ----------

def upload_track(track, chat_id, reply_markup=None, disable_notification=False, loading=None):
    """Download into RAM and upload to `chat_id`. Returns the Message the user sees.

    With `loading` given, the ⌛ loading message is edited IN PLACE into the audio message —
    no redundant delete+send. Falls back to a fresh audio message on any failure.
    """
    if track["duration"] > MAX_TRACK_SECONDS:
        raise RuntimeError("Track is longer than 20 minutes")
    cover_job = SIDE_POOL.submit(fetch_cover, track.get("cover"))  # in parallel with the audio
    data, ext = download_audio(track)
    cover, thumb = cover_job.result()
    data = tag_audio(data, ext, track, cover)
    if len(data) > MAX_UPLOAD_BYTES:
        raise RuntimeError("File is larger than 50 MB")
    audio = io.BytesIO(data)  # straight from RAM to Telegram, no disk
    audio.name = safe_filename(f"{track['artist']} - {track['title']}") + "." + ext

    def _send_fresh():
        audio.seek(0)  # a timed-out attempt leaves the stream at EOF; rewind before retrying
        return bot.send_audio(
            chat_id, audio, title=track["title"], performer=track["artist"],
            duration=track["duration"] or None, thumbnail=thumb, caption=audio_caption(track),
            reply_markup=reply_markup, disable_notification=disable_notification,
            timeout=UPLOAD_TIMEOUT)  # a 50 MB upload must not hit the 30 s default read timeout

    if loading:
        try:
            audio.seek(0)
            media = types.InputMediaAudio(
                audio, thumbnail=thumb, caption=audio_caption(track),
                duration=track["duration"] or None,
                performer=track["artist"], title=track["title"])
            msg = loading.edit_media(media, reply_markup=reply_markup)
            if msg:
                if msg.audio:
                    cache_set("tgfile2:" + track["url"], msg.audio.file_id)
                _bot_status.add_track_download()
                return msg
            log.info("in-place audio edit failed, sending a fresh message")
            loading.delete()
        except Exception as e:
            log.info("in-place audio edit failed (%s), sending a fresh message", type(e).__name__)
            loading.delete()

    msg = with_retry(_send_fresh, attempts=2, log_ctx="send_audio")
    if msg.audio:
        cache_set("tgfile2:" + track["url"], msg.audio.file_id)
    _bot_status.add_track_download()
    return msg


def send_track(chat_id, track, user_id=None):
    """Send the track. Returns "ok", "protected" or "error".

    The delivered audio carries Slow/Nightcore/Bass buttons too: pressing one
    re-processes the very file the bot sent (its file_id cached under
    fxfile:t<media key>), exactly like the recognition-card buttons process
    the user's own upload.
    """
    fx_id = "t" + media_key(track["url"])
    kb = audio_keyboard(track, fx_cache_id=fx_id)
    cached_id = cache_get("tgfile2:" + track["url"], ttl=None)
    if cached_id:
        cache_set("fxfile:" + fx_id, cached_id)
        try:
            bot.send_audio(chat_id, cached_id, caption=audio_caption(track), reply_markup=kb,
                           timeout=UPLOAD_TIMEOUT)
            return "ok"
        except Exception:
            log.info("cached file_id expired, downloading again")
            store.delete("tgfile2:" + track["url"])  # drop the stale id; the re-upload stores a fresh one
            store.delete("fxfile:" + fx_id)

    started = time.monotonic()
    loading = loading_message(chat_id, "⌛")
    try:
        with chat_action(chat_id, "upload_document"):
            msg = upload_track(track, chat_id, reply_markup=audio_keyboard(track), loading=loading)
        # Fresh upload: the file_id exists only now. Cache it for the effect
        # buttons and attach them by editing the sent message's keyboard.
        file_id = getattr(getattr(msg, "audio", None), "file_id", None) \
            or cache_get("tgfile2:" + track["url"], ttl=None)
        if file_id and msg is not None:
            cache_set("fxfile:" + fx_id, file_id)
            try:
                bot.edit_message_reply_markup(chat_id, msg.message_id, reply_markup=kb)
            except Exception as e:
                log.info("track effect buttons edit failed (%s)", type(e).__name__)
        log.info("sent %s in %.1fs", track["url"], time.monotonic() - started)
        return "ok"
    except ProtectedTrackError as e:
        log.info("protected track %s: %s", track["url"], e)
        mark_protected(track)
        if loading and loading.edit_text(t("protected_removed")):
            return "protected"
        try:
            bot.send_message(chat_id, t("protected_removed"))
        except Exception:
            pass
        return "protected"
    except Exception:
        log.exception("download failed")
        if loading and loading.edit_text(t("track_failed")):
            return "error"
        try:
            bot.send_message(chat_id, t("track_failed"))
        except Exception:
            pass
        return "error"


def file_id_for_inline(track, user_id):
    """Get a Telegram file_id for a track (needed to put audio into an inline message)."""
    cached_id = cache_get("tgfile2:" + track["url"], ttl=None)
    if cached_id:
        return cached_id
    target = STORAGE_CHAT_ID or user_id
    msg = upload_track(track, target, disable_notification=True)
    if not STORAGE_CHAT_ID:
        try:
            bot.delete_message(target, msg.message_id)  # file_id stays valid after deletion
        except Exception:
            pass
    return msg.audio.file_id


_inline_busy = set()
_inline_lock = threading.Lock()


def fill_inline_message(track_id, inline_message_id, user_id):
    """Put the real audio into an inline placeholder message (only one worker per message)."""
    with _inline_lock:
        if inline_message_id in _inline_busy:
            return
        _inline_busy.add(inline_message_id)
    track = None
    try:
        track = get_track(track_id)
        file_id = file_id_for_inline(track, user_id)
        # One retry: a transient API read timeout used to leave the inline
        # placeholder stuck on the "▶ Load audio" button forever.
        with_retry(
            lambda: bot.edit_message_media(
                types.InputMediaAudio(file_id, caption=audio_caption(track), parse_mode="HTML"),
                inline_message_id=inline_message_id, reply_markup=audio_keyboard(track, inline=True)),
            attempts=2, base_delay=1.0, log_ctx="edit_message_media")
    except Exception as e:
        log.warning("inline upload failed: %s", e)
        if isinstance(e, ProtectedTrackError):
            if track:
                mark_protected(track)
            text = t("inline_protected")
        elif not STORAGE_CHAT_ID and ("403" in str(e) or "chat not found" in str(e)):
            text = t("inline_press_start", bot=BOT_USERNAME)
        else:
            text = t("inline_failed")
        try:
            bot.edit_message_text(text, inline_message_id=inline_message_id)
        except Exception:
            pass
    finally:
        with _inline_lock:
            _inline_busy.discard(inline_message_id)


# ---------- song recognition ----------

def shazam_card(result):
    lines = [f"<b>{esc(result['title'])}</b>", esc(result["artist"])]
    details = [(t(f"card_{k}"), result.get(k)) for k in ("album", "released", "genre")]
    details = [f"{label}: {esc(v)}" for label, v in details if v]
    if details:
        lines.append("<blockquote>" + "\n".join(details) + "</blockquote>")
    return "\n".join(lines)


def stream_draft(chat_id, draft_id, text):
    """Stream an animated partial rich message (Bot API 10.1). Private chats only.

    Drafts are ephemeral ~30 s previews — they disappear by themselves, so they
    only carry progress text, never the final content (that goes through a normal message).
    Returns True when the draft went out.
    """
    if not is_private(chat_id) or not draft_id:
        return False
    try:
        bot.send_rich_message_draft(chat_id, draft_id,
                                    types.InputRichMessage(html=f"<b>{text}</b>"))
        return True
    except Exception as e:
        log.info("rich draft failed (%s)", type(e).__name__)
        return False


def recognize(chat_id, reply_to, cache_id, load_file, react_on=None):
    """Shared recognition flow: 🔍 → Shazam → cover card → track list.

    The track search starts in the background the moment Shazam succeeds, so the
    cover card and the search run in PARALLEL — the results are delivered once both
    are ready. Private chats get animated rich-message drafts for progress; in
    groups a durable 🔍 message is edited into the results.

    `load_file(path)` writes the audio/video to recognise into `path`.
    `react_on` is the user's message to put reactions on (if any).
    """
    reply = reply_params(reply_to)
    private = is_private(chat_id)
    cached = cache_get("shazam:" + cache_id)
    draft_id = None
    loading = None
    if cached is None:
        if react_on:
            react(chat_id, react_on, "👀")
        if private:
            draft_id = random.randint(1, 2 ** 32 - 1)
            stream_draft(chat_id, draft_id, esc(t("draft_finding")))
        else:
            loading = loading_message(chat_id, "🔍", reply_to)
        try:
            with chat_action(chat_id, "typing"), ram_tempdir() as d:
                path = os.path.join(d, "input")
                load_file(path)
                result = identify(path, use_gpu=BOT_USE_GPU)
        except Exception as e:
            log.warning("identify failed: %s", e, exc_info=not isinstance(e, MediaError))
            if react_on:
                react(chat_id, react_on, None)
            text = t(e.key) if isinstance(e, MediaError) else t("identify_failed")
            if loading and loading.edit_text(text):
                return
            try:
                bot.send_message(chat_id, text, reply_parameters=reply)
            except Exception:
                pass
            return
        cached = result or {}
        cache_set("shazam:" + cache_id, cached)
        if draft_id:
            stream_draft(chat_id, draft_id, esc(t("draft_searching")))
    elif private:
        # Cache hit — no identify phase, but the track search still needs covering
        # in private chats.
        draft_id = random.randint(1, 2 ** 32 - 1)

    if not cached:
        if react_on:
            react(chat_id, react_on, "🤔")
        if loading and loading.edit_text(t("not_recognized")):
            return
        try:
            bot.send_message(chat_id, t("not_recognized"), reply_parameters=reply)
        except Exception:
            pass
        return

    if react_on:
        react(chat_id, react_on, "🔥")
    # Search in the background while the cover card is being sent/rendered.
    search_job = None
    try:
        search_job = SIDE_POOL.submit(search_by_recognition, cached)
    except Exception as e:
        log.info("could not start parallel search (%s)", type(e).__name__)
    card = shazam_card(cached)
    try:
        if cached.get("cover"):
            with_effect(bot.send_photo, chat_id, cached["cover"], caption=card, reply_parameters=reply,
                        reply_markup=effects_keyboard(cache_id), effect=EFFECT_FIRE)
        else:
            with_effect(bot.send_message, chat_id, card, reply_parameters=reply,
                        reply_markup=effects_keyboard(cache_id), effect=EFFECT_FIRE)
    except Exception:
        bot.send_message(chat_id, card, reply_markup=effects_keyboard(cache_id))
    # Fallback chain over Artist+Title / Title / ISRC (MusicBrainz): the first
    # query that actually yields a downloadable file wins — it runs in parallel.
    send_search(chat_id, f"{cached['artist']} {cached['title']}",
                header=f"🎧 <b>{esc(cached['title'])}</b> — {esc(cached['artist'])}",
                search_job=search_job, loading=loading, no_loading=(draft_id is not None),
                draft_id=draft_id)


def telegram_file_loader(file_id):
    def load(path):
        with open(path, "wb") as f:
            f.write(bot.download_file(bot.get_file(file_id).file_path))
    return load


def handle_identify(message, file_id, file_unique_id, file_size):
    if file_size and file_size > MAX_GETFILE_BYTES and cache_get("shazam:" + file_unique_id) is None:
        bot.reply_to(message, t("file_too_big_20"))
        return
    # Remember the source file so the recognition card's effect buttons can
    # re-process the ORIGINAL upload without asking the user to resend it.
    cache_set("fxfile:" + file_unique_id, file_id)
    recognize(message.chat.id, message.message_id, file_unique_id, telegram_file_loader(file_id),
              react_on=message.message_id)


# ---------- media downloader (links) ----------
# UPLOAD_TIMEOUT is defined in CONFIG above (shared with upload_track).

MEDIA_TTL = 7 * 24 * 60 * 60


def media_key(url):
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def media_keyboard(key):
    kb = types.InlineKeyboardMarkup()
    kb.row(types.InlineKeyboardButton(t("btn_find_music"), callback_data=f"fm:{key}"),
           types.InlineKeyboardButton(t("btn_audio"), callback_data=f"ma:{key}"))
    kb.row(types.InlineKeyboardButton(t("btn_circle"), callback_data=f"vc:{key}"))
    return kb


def _input_file(item):
    if "file_id" in item:
        return item["file_id"]
    f = io.BytesIO(item["data"])
    f.name = item["name"]
    return f


def _media_input(item, caption=None):
    """Build a Telegram InputMedia* for a downloaded media item (edit_message_media path)."""
    f = io.BytesIO(item["data"])
    f.name = item.get("name", "file")
    kind = item["kind"]
    if kind == "video":
        return types.InputMediaVideo(f, caption=caption, supports_streaming=True)
    if kind == "animation":
        return types.InputMediaAnimation(f, caption=caption)
    if kind == "audio":
        return types.InputMediaAudio(f, caption=caption)
    if kind == "document":
        return types.InputMediaDocument(f, caption=caption)
    return types.InputMediaPhoto(f, caption=caption)


def _sent_record(msg, fallback_kind):
    """(kind, file_id) of a sent message, used to resend the same post instantly."""
    for kind in ("video", "animation", "audio", "document"):
        obj = getattr(msg, kind, None)
        if obj:
            return [kind, obj.file_id]
    if msg.photo:
        return ["photo", msg.photo[-1].file_id]
    return [fallback_kind, None]


SENDERS = {"video": "send_video", "photo": "send_photo", "animation": "send_animation",
           "audio": "send_audio", "document": "send_document"}


def _send_one(chat_id, item, reply_to=None, caption=None, reply_markup=None):
    kind = item["kind"]
    kwargs = {"caption": caption, "reply_markup": reply_markup, "reply_parameters": reply_params(reply_to),
              "timeout": UPLOAD_TIMEOUT}
    try:
        send = getattr(bot, SENDERS[kind])
        msg = send(chat_id, _input_file(item), supports_streaming=True, **kwargs) if kind == "video" \
            else send(chat_id, _input_file(item), **kwargs)
    except apihelper.ApiTelegramException as e:
        if "file_id" in item or kind == "document":
            raise
        log.info("send_%s refused (%s), sending as a file", kind, e)
        msg = bot.send_document(chat_id, _input_file(item), **kwargs)
    return _sent_record(msg, kind)


def _send_group(chat_id, chunk, reply_to, caption):
    media = []
    for i, item in enumerate(chunk):
        # Animations must go out as InputMediaAnimation — wrapping GIF
        # bytes in InputMediaVideo is what Telegram refused for carousel
        # GIFs ("Wrong file type" on the whole album).
        if item["kind"] == "photo":
            cls, extra = types.InputMediaPhoto, {}
        elif item["kind"] == "animation":
            cls, extra = types.InputMediaAnimation, {}
        else:
            cls, extra = types.InputMediaVideo, {"supports_streaming": True}
        media.append(cls(_input_file(item), caption=caption if i == 0 else None, **extra))
    try:
        msgs = bot.send_media_group(chat_id, media, reply_parameters=reply_params(reply_to),
                                    timeout=UPLOAD_TIMEOUT)
        return [_sent_record(m, item["kind"]) for m, item in zip(msgs, chunk)]
    except apihelper.ApiTelegramException as e:
        log.info("media group refused (%s), sending one by one", e)
        return [_send_one(chat_id, item, reply_to if i == 0 else None, caption if i == 0 else None)
                for i, item in enumerate(chunk)]


def send_media_items(chat_id, items, key, reply_to, loading=None):
    """Send a downloaded post: one video/photo, or a carousel as albums of up to 10.

    With `loading` given, the post-music question line is edited into the loading message
    instead of being posted as a new one. For a single-item download the caller edits the
    loading message into the media itself (see handle_link).
    """
    caption = audio_caption()
    visual = [i for i in items if i["kind"] in ("photo", "video", "animation")]
    rest = [i for i in items if i not in visual]
    sent = []
    if len(visual) == 1 and len(items) == 1:
        item = visual[0]
        kb = media_keyboard(key) if item["kind"] in ("video", "animation") else None
        sent.append(_send_one(chat_id, item, reply_to, caption, kb))
    elif visual:
        for start in range(0, len(visual), 10):
            chunk = visual[start:start + 10]
            first = start == 0
            if len(chunk) == 1:
                sent.append(_send_one(chat_id, chunk[0], reply_to if first else None, caption if first else None))
            else:
                sent.extend(_send_group(chat_id, chunk, reply_to if first else None, caption if first else None))
        if any(i["kind"] != "photo" for i in visual) or rest:
            # albums can't carry buttons, so they go in a small message below
            if loading:
                loading.edit_text(t("post_music_question"), media_keyboard(key))
            else:
                bot.send_message(chat_id, t("post_music_question"), reply_markup=media_keyboard(key))
    for item in rest:  # e.g. the sound of a TikTok photo slideshow
        sent.append(_send_one(chat_id, item, None, caption))
    return sent


def _instagram_music_note(url):
    """Return an HTML caption for the music used in an Instagram post, or None.

    Bounded (short timeout, best-effort) — the embed page is parsed for
    clips_music_attribution_info; no login/cookies needed for public posts."""
    try:
        track = best_track_in_post(url)
    except Exception as e:
        log.info("Instagram music detection failed (%s)", type(e).__name__)
        return None
    if not track:
        return None
    title = track.get("title")
    artist = track.get("artist") or ""
    if not title:
        return None
    label = f"🎵 <b>{esc(title)}</b>" + (f" — {esc(artist)}" if artist else "")
    return label


def handle_link(message, url, user_id=None):
    chat_id, reply_to = message.chat.id, message.message_id
    user_id = user_id if user_id is not None else message.from_user.id
    key = media_key(url)
    if not cache_get("media:" + key, ttl=None):
        cache_set("media:" + key, {"url": url, "title": None})

    cached = cache_get("tgmedia:" + url, ttl=None)
    if cached:
        try:
            send_media_items(chat_id, [{"kind": k, "file_id": fid} for k, fid in cached], key, reply_to)
            return
        except Exception as e:
            log.info("cached media expired (%s), downloading again", e)

    started = time.monotonic()
    loading = loading_message(chat_id, "⌛", reply_to)
    try:
        with chat_action(chat_id, "upload_video"):
            result = download_media(url)
            if result.get("title"):
                cache_set("media:" + key, {"url": url, "title": result["title"]})
            items = result["items"]
            single = len(items) == 1 and items[0]["kind"] in ("video", "photo", "animation", "audio")
            if single:
                # one post = one message: edit the ⌛ loading message into the media itself
                item = items[0]
                kb = media_keyboard(key) if item["kind"] in ("video", "animation") else None
                msg = loading.edit_media(_media_input(item, caption=audio_caption()), reply_markup=kb) if loading else None
                if msg:
                    sent = [_sent_record(msg, item["kind"])]
                else:
                    sent = send_media_items(chat_id, items, key, reply_to)
                    if loading:
                        loading.delete()
            else:
                visual = [i for i in items if i["kind"] in ("photo", "video", "animation")]
                rest = [i for i in items if i not in visual]
                needs_question = any(i["kind"] != "photo" for i in visual) or rest
                sent = send_media_items(chat_id, items, key, reply_to, loading=loading)
                if loading and not needs_question:
                    # photos-only album: fold the loading message into a small summary
                    loading.edit_text(t("items_sent", n=len(sent)))
    except MediaError as e:
        if loading and loading.edit_text(t(e.key)):
            return
        try:
            bot.send_message(chat_id, t(e.key), reply_parameters=reply_params(reply_to))
        except Exception:
            pass
        return
    except Exception:
        log.exception("media download failed for %s", url)
        if loading and loading.edit_text(t("link_failed")):
            return
        try:
            bot.send_message(chat_id, t("link_failed"), reply_parameters=reply_params(reply_to))
        except Exception:
            pass
        return
    log.info("media %s sent in %.1fs (%d items)", url, time.monotonic() - started, len(sent))
    if sent and all(fid for _, fid in sent):
        cache_set("tgmedia:" + url, sent)
    # Instagram music attribution: surface the track used in the post.
    if is_instagram_post(url):
        note = _instagram_music_note(url)
        if note:
            bot.send_message(chat_id, note, reply_parameters=reply_params(reply_to))


def _message_video(message):
    media = message.video or message.animation or message.video_note
    return media if media and (media.file_size or 0) <= MAX_GETFILE_BYTES else None


def find_music_in_post(message, key):
    """'🎵 Find the music' button: recognise the song used in a downloaded video."""
    media = _message_video(message)
    source = cache_get("media:" + key, ttl=None) or {}

    def load(path):
        if media:  # the video is already in Telegram — no need to touch the site again
            telegram_file_loader(media.file_id)(path)
            return
        if not source.get("url"):
            raise MediaError("err_old_post")
        with open(path, "wb") as f:
            f.write(download_media_audio(source["url"]))

    recognize(message.chat.id, message.message_id, media.file_unique_id if media else "post:" + key, load)


def send_post_audio(message, key, user_id=None):
    """'🎧 Audio' button: the soundtrack of a downloaded video as MP3."""
    chat_id, reply_to = message.chat.id, message.message_id
    user_id = user_id if user_id is not None else message.from_user.id
    cached_id = cache_get("tgpostaudio:" + key, ttl=None)
    if cached_id:
        try:
            bot.send_audio(chat_id, cached_id, caption=audio_caption(), reply_parameters=reply_params(reply_to))
            return
        except Exception:
            pass
    media = _message_video(message)
    source = cache_get("media:" + key, ttl=None) or {}
    loading = loading_message(chat_id, "⌛", reply_to)
    try:
        with chat_action(chat_id, "upload_voice"):
            if media:
                data = to_mp3(bot.download_file(bot.get_file(media.file_id).file_path))
            elif source.get("url"):
                data = download_media_audio(source["url"])
            else:
                raise MediaError("err_old_post")
            if len(data) > MAX_UPLOAD_BYTES:
                raise TooBigError()
            audio = io.BytesIO(data)
            audio.name = safe_filename(source.get("title") or f"{BOT_USERNAME or 'audio'} {key[:6]}") + ".mp3"
            if loading:
                # edit the ⌛ loading message into the audio itself
                audio.seek(0)
                media_obj = types.InputMediaAudio(audio, caption=audio_caption())
                msg = loading.edit_media(media_obj, reply_markup=None)
                if msg:
                    if msg.audio:
                        cache_set("tgpostaudio:" + key, msg.audio.file_id)
                    return
                log.info("in-place post audio edit failed, sending a fresh message")
            audio.seek(0)
            msg = bot.send_audio(chat_id, audio, caption=audio_caption(), reply_parameters=reply_params(reply_to),
                                 timeout=UPLOAD_TIMEOUT)
            if loading:
                loading.delete()
    except MediaError as e:
        if loading and loading.edit_text(t(e.key)):
            return
        try:
            bot.send_message(chat_id, t(e.key), reply_parameters=reply_params(reply_to))
        except Exception:
            pass
        return
    except Exception:
        log.exception("post audio failed")
        if loading and loading.edit_text(t("post_audio_failed")):
            return
        try:
            bot.send_message(chat_id, t("post_audio_failed"), reply_parameters=reply_params(reply_to))
        except Exception:
            pass
        return
    if msg.audio:
        cache_set("tgpostaudio:" + key, msg.audio.file_id)


def send_circle(chat_id, data, reply_to=None):
    """Convert video bytes to a Telegram round video_note and send it.
    Conversion lives in circle_video.py (one ffmpeg pass, ≤60 s square)."""
    video = io.BytesIO(make_circle(data))
    video.name = "circle.mp4"
    with chat_action(chat_id, "upload_video_note"):
        return bot.send_video_note(chat_id, video, reply_parameters=reply_params(reply_to),
                                   timeout=UPLOAD_TIMEOUT)


CIRCLE_WAIT_SECONDS = 5 * 60  # /circle waiting mode: how long the bot expects a video


def _arm_circle_wait(user_id):
    """Enter waiting mode: the NEXT video this user sends is rounded."""
    cache_set(f"circle_wait:{user_id}", time.time())


def _clear_circle_wait(user_id):
    try:
        store.delete(f"circle_wait:{user_id}")
    except Exception:
        pass


def _circle_waiting(user_id):
    """True while this user's /circle waiting window is still open."""
    started = cache_get(f"circle_wait:{user_id}", ttl=None)
    try:
        return bool(started) and (time.time() - float(started)) < CIRCLE_WAIT_SECONDS
    except (TypeError, ValueError):
        return False


def _consume_circle_wait(user_id):
    """True (and clear) when a video arriving now should become a circle."""
    waiting = _circle_waiting(user_id)
    _clear_circle_wait(user_id)
    return waiting


def _reply_media(message):
    """(file_object, kind) for the media inside a message, or (None, None).

    kind ∈ photo/video/animation/audio/voice. Photos resolve to the
    largest size; documents are classified by their MIME type."""
    if message is None:
        return None, None
    if message.photo:
        return message.photo[-1], "photo"
    if message.video:
        return message.video, "video"
    if message.video_note:
        return message.video_note, "video"
    if message.animation:
        return message.animation, "animation"
    if message.audio:
        return message.audio, "audio"
    if message.voice:
        return message.voice, "voice"
    document = message.document
    if document:
        mime = (document.mime_type or "").lower()
        if mime.startswith("image/"):
            return document, "photo"
        if mime.startswith("video/"):
            return document, "video"
        if mime.startswith("audio/"):
            return document, "audio"
    return None, None


def _telegram_media_bytes(file_id):
    """Bytes of a media file the bot can see (≤20 MB Bot API download cap)."""
    return bot.download_file(bot.get_file(file_id).file_path)


def media_info_text(data, kind_hint=None):
    """Media info card from the header probe (media_probe) — no decoding."""
    info = _probe_media_bytes(data)
    kind = info.get("kind") or kind_hint or "?"
    lines = [f"📄 <b>{t('info_media')}</b>",
             f"{t('info_kind')}: <code>{esc(str(kind))}</code>",
             f"{t('info_size')}: {len(data) / 1_000_000:.1f} MB"]
    if info.get("width") and info.get("height"):
        lines.append(f"{t('info_dimensions')}: {info['width']}×{info['height']}")
    if info.get("duration"):
        lines.append(f"{t('info_duration')}: {format_duration(int(info['duration']))}")
    if info.get("frames"):
        lines.append(f"{t('info_frames')}: {info['frames']}")
    if info.get("bitrate"):
        lines.append(f"{t('info_bitrate')}: {info['bitrate'] // 1000} kbps")
    if info.get("animated"):
        lines.append(f"🎞 {t('info_animated')}")
    return "\n".join(lines)


def _qr_png(text):
    """Text/link → QR code PNG bytes (qrcode package)."""
    import qrcode
    buf = io.BytesIO()
    qrcode.make(text).save(buf, format="PNG")
    return buf.getvalue()


def coin_flip():
    return t("coin_heads") if random.random() < 0.5 else t("coin_tails")


def run_audio_effect(message, effect):
    """Reply-to-audio effects (/slow, /nightcore, /bass): process the replied
    audio/voice/video in one ffmpeg pass and send the MP3 back."""
    replied = message.reply_to_message
    file_obj, kind = _reply_media(replied)
    if file_obj is None or kind not in ("audio", "voice", "video"):
        bot.reply_to(message, t("effect_hint"))
        return
    if getattr(file_obj, "file_size", 0) and file_obj.file_size > MAX_GETFILE_BYTES:
        bot.reply_to(message, t("file_too_big_20"))
        return
    try:
        data = apply_effect(_telegram_media_bytes(file_obj.file_id), effect)
    except Exception as e:
        log.info("audio effect %s failed (%s)", effect, type(e).__name__)
        bot.reply_to(message, t("effect_failed"))
        return
    audio = io.BytesIO(data)
    audio.name = f"{effect}.mp3"
    with chat_action(message.chat.id, "upload_audio"):
        bot.send_audio(message.chat.id, audio, caption=t(f"fx_{effect}"),
                       reply_parameters=reply_params(replied.message_id),
                       timeout=UPLOAD_TIMEOUT)


def _fx_row(cache_id):
    """Slow/Nightcore/Bass buttons applying an effect to the cached file."""
    return [types.InlineKeyboardButton(t("btn_fx_slow"), callback_data=f"fxs:{cache_id}"),
            types.InlineKeyboardButton(t("btn_fx_nightcore"), callback_data=f"fxn:{cache_id}"),
            types.InlineKeyboardButton(t("btn_fx_bass"), callback_data=f"fxb:{cache_id}")]


def effects_keyboard(cache_id):
    """Effect buttons under the recognition card (user-sent audio/video)."""
    kb = types.InlineKeyboardMarkup()
    kb.row(*_fx_row(cache_id))
    return kb


def run_card_effect(chat_id, reply_to, effect, cache_id):
    """Effect button (recognition card or delivered track): process the
    cached file — the user's original upload (fxfile:<unique_id> from
    handle_identify) or the ready audio the bot sent for this track
    (fxfile:t<media key> from send_track) — and reply with the effected
    MP3 right under that message — no re-sending, no typing."""
    file_id = cache_get("fxfile:" + cache_id, ttl=None)
    if not file_id:
        bot.send_message(chat_id, t("fx_gone"), reply_parameters=reply_params(reply_to))
        return
    try:
        data = apply_effect(_telegram_media_bytes(file_id), effect)
    except Exception as e:
        log.info("card effect %s failed (%s)", effect, type(e).__name__)
        bot.send_message(chat_id, t("effect_failed"), reply_parameters=reply_params(reply_to))
        return
    audio = io.BytesIO(data)
    audio.name = f"{effect}.mp3"
    with chat_action(chat_id, "upload_audio"):
        bot.send_audio(chat_id, audio, caption=t(f"fx_{effect}"),
                       reply_parameters=reply_params(reply_to), timeout=UPLOAD_TIMEOUT)


def run_sticker(message):
    """Reply to a photo/video with /sticker → 512×512 WebP sticker."""
    replied = message.reply_to_message
    file_obj, kind = _reply_media(replied)
    if file_obj is None or kind not in ("photo", "video", "animation"):
        bot.reply_to(message, t("sticker_hint"))
        return
    if getattr(file_obj, "file_size", 0) and file_obj.file_size > MAX_GETFILE_BYTES:
        bot.reply_to(message, t("file_too_big_20"))
        return
    try:
        webp = make_sticker(_telegram_media_bytes(file_obj.file_id),
                            is_video=kind in ("video", "animation"))
    except Exception as e:
        log.info("sticker failed (%s)", type(e).__name__)
        bot.reply_to(message, t("sticker_failed"))
        return
    buf = io.BytesIO(webp)
    buf.name = "sticker.webp"
    with chat_action(message.chat.id, "upload_photo"):
        bot.send_sticker(message.chat.id, buf,
                         reply_parameters=reply_params(replied.message_id))


def run_gif(message):
    """Reply to a video with /gif → looping GIF animation (first 10 s)."""
    replied = message.reply_to_message
    file_obj, kind = _reply_media(replied)
    if file_obj is None or kind not in ("video", "animation", "photo"):
        bot.reply_to(message, t("gif_hint"))
        return
    if getattr(file_obj, "file_size", 0) and file_obj.file_size > MAX_GETFILE_BYTES:
        bot.reply_to(message, t("file_too_big_20"))
        return
    try:
        gif = make_gif(_telegram_media_bytes(file_obj.file_id))
    except Exception as e:
        log.info("gif failed (%s)", type(e).__name__)
        bot.reply_to(message, t("gif_failed"))
        return
    buf = io.BytesIO(gif)
    buf.name = "clip.gif"
    with chat_action(message.chat.id, "upload_video"):
        bot.send_animation(message.chat.id, buf,
                           reply_parameters=reply_params(replied.message_id),
                           timeout=UPLOAD_TIMEOUT)


def run_info(message):
    """Reply to any media with /info → header-probe info card."""
    replied = message.reply_to_message
    file_obj, kind = _reply_media(replied)
    if file_obj is None:
        bot.reply_to(message, t("info_hint"))
        return
    if getattr(file_obj, "file_size", 0) and file_obj.file_size > MAX_GETFILE_BYTES:
        bot.reply_to(message, t("file_too_big_20"))
        return
    try:
        data = _telegram_media_bytes(file_obj.file_id)
    except Exception as e:
        log.info("media info download failed (%s)", type(e).__name__)
        bot.reply_to(message, t("info_failed"))
        return
    bot.reply_to(message, media_info_text(data, kind_hint=kind))


def send_circle_for_key(chat_id, key, reply_to=None):
    """'⭕ Circle' button under a sent video: reuse the file_id Telegram
    already has for that post when possible; download the post again as
    a fallback. Raises CircleError when no video source is available."""
    source = cache_get("media:" + key, ttl=None) or {}
    url = source.get("url")
    sent = cache_get("tgmedia:" + url, ttl=None) if url else None
    for kind, file_id in sent or []:
        if kind in ("video", "animation") and file_id:
            data = bot.download_file(bot.get_file(file_id).file_path)
            send_circle(chat_id, data, reply_to)
            return
    if url:
        result = download_media(url)
        for item in result["items"]:
            if item["kind"] in ("video", "animation"):
                send_circle(chat_id, item["data"], reply_to)
                return
    raise CircleError("no video source for this post")


# ---------- texts ----------

def welcome_text():
    return t("welcome")


def help_text():
    return t("help", me=esc(f"@{BOT_USERNAME}" if BOT_USERNAME else "@bot"))


def help_keyboard():
    kb = types.InlineKeyboardMarkup()
    kb.row(SwitchInlineButton(t("btn_try_inline"), current_chat=True))
    kb.row(SwitchInlineButton(t("btn_share_bot")), types.InlineKeyboardButton(t("btn_language"), callback_data="langmenu"))
    return kb


# /help sections — every section is an inline button; tapping it edits the
# help message in place via callback_query (see `help:<section>` below).
HELP_SECTIONS = ("search", "download", "commands", "support")


def _help_section_rows(kb):
    kb.row(types.InlineKeyboardButton(t("btn_help_search"), callback_data="help:search"),
           types.InlineKeyboardButton(t("btn_help_download"), callback_data="help:download"))
    kb.row(types.InlineKeyboardButton(t("btn_help_commands"), callback_data="help:commands"),
           types.InlineKeyboardButton(t("btn_help_support"), callback_data="help:support"))
    return kb


def help_menu_keyboard():
    """The /help landing keyboard: four section buttons + utilities."""
    kb = _help_section_rows(types.InlineKeyboardMarkup())
    kb.row(SwitchInlineButton(t("btn_try_inline"), current_chat=True))
    kb.row(SwitchInlineButton(t("btn_share_bot")),
           types.InlineKeyboardButton(t("btn_language"), callback_data="langmenu"))
    return kb


def help_section_keyboard(section=None):
    """Section view: the four sections (so the user can jump around) + back."""
    kb = _help_section_rows(types.InlineKeyboardMarkup())
    kb.row(types.InlineKeyboardButton(t("btn_help_back"), callback_data="help:back"))
    kb.row(types.InlineKeyboardButton(t("btn_language"), callback_data="langmenu"))
    return kb


def help_section_text(section):
    """Body of one help section (falls back to the menu for unknown ids)."""
    if section in HELP_SECTIONS:
        return t(f"help_body_{section}", me=esc(f"@{BOT_USERNAME}" if BOT_USERNAME else "@bot"))
    return t("help_menu", me=esc(f"@{BOT_USERNAME}" if BOT_USERNAME else "@bot"))


def show_help_section(call, section):
    """Edit the help message into a section (callback_query handler body)."""
    chat_id, message_id = call.message.chat.id, call.message.message_id
    if section in HELP_SECTIONS:
        text, kb = help_section_text(section), help_section_keyboard(section)
    else:  # "back" / "menu" / anything unknown -> the section menu
        text, kb = help_section_text(None), help_menu_keyboard()
    if _edit_text(chat_id, message_id, text, kb):
        return
    try:  # message too old / edit refused — send a fresh one
        bot.send_message(chat_id, text, reply_markup=kb, link_preview_options=NO_PREVIEW)
    except Exception as e:
        log.info("help section send failed (%s)", type(e).__name__)


def help_rich_html(user_id=None):
    """The /help body as rich HTML with buttons inside (Bot API 10.3, private chats).

    The same text as the classic help is reused (raw newlines become <br>); the buttons live
    inside the message body as <tg-button-row> / <tg-button> elements instead of a reply
    keyboard. The Mini App button (private chats only) gets the same treatment — admins
    get the Admin Panel button, everyone else the player button.
    """
    head = help_text().replace("\n", "<br>")
    rows = [
        '<tg-button-row align="center">'
        f'<tg-button type="switch_inline_query_current_chat">{t("btn_try_inline")}</tg-button>'
        '</tg-button-row>',
        '<tg-button-row align="center">'
        f'<tg-button type="switch_inline_query" query="">{t("btn_share_bot")}</tg-button>'
        f'<tg-button type="callback_data" data="langmenu">{t("btn_language")}</tg-button>'
        '</tg-button-row>',
    ]
    if WEBAPP_URL:
        admin = is_admin(user_id) if user_id else False
        url = WEBAPP_URL.rstrip("/") + ("/#admin" if admin else "")
        btn_text = t("btn_admin_panel") if admin else t("btn_open_miniapp")
        rows.append(
            '<tg-button-row align="center">'
            f'<tg-button type="web_app" style="success" url="{html.escape(url)}">{btn_text}</tg-button>'
            '</tg-button-row>')
    return head + "".join(rows)


def send_classic_help(chat_id):
    """The classic keyboard-message help (used in groups/channels and as fallback)."""
    bot.send_message(chat_id, help_text(), reply_markup=help_keyboard(),
                     link_preview_options=NO_PREVIEW)


def send_rich_help(chat_id, user_id=None):
    """Send /help as a rich message with buttons inside (private chats).

    Returns the Message on success; False on any rejection so the caller can fall back to
    the classic keyboard-message help.
    """
    if not is_private(chat_id) or not bot:
        return False
    try:
        msg = bot.send_rich_message(chat_id, types.InputRichMessage(html=help_rich_html(user_id)))
        return msg or False
    except Exception as e:
        log.info("rich help failed (%s) — using classic help", type(e).__name__)
        return False


def setup_menu_button():
    """Point the default menu button at the Mini App (when WEBAPP_URL is set).

    The bot's menu button opens the Web App; the URL must be registered with
    BotFather (`/newapp`) for Telegram to honor it. Failing this is non-fatal.
    """
    if not BOT_USERNAME or not WEBAPP_URL:
        return
    try:
        bot.set_chat_menu_button(menu_button=types.MenuButtonWebApp(
            "Music", types.WebAppInfo(WEBAPP_URL)))
        log.info("Menu button set to Mini App")
    except Exception as e:
        log.warning("Could not set menu button (%s); register the Mini App with BotFather instead", e)


# ---------- official-site branding (kuyim.uz assets) ----------

BRAND_SITE = "kuyim.uz"
BRAND_GIF_URL = "https://raw.githubusercontent.com/ahmadjon09/Kuyim/main/public/bot-loop.gif"
BRAND_LOGO_URL = "https://raw.githubusercontent.com/ahmadjon09/Kuyim/main/public/icon-192.png"
_BRAND_CACHE = {}


def _brand_asset_dir():
    try:
        path = "/data/musics/assets"
        os.makedirs(path, exist_ok=True)
        return path
    except Exception:
        path = os.path.join(tempfile.gettempdir(), "musics-brand-assets")
        os.makedirs(path, exist_ok=True)
        return path


def _fetch_brand_asset(url, filename, magic):
    """Download a brand asset once (then serve from the local cache) and
    verify its magic bytes. None on any failure — branding is cosmetic
    and must never break bot startup."""
    if filename in _BRAND_CACHE:
        return _BRAND_CACHE[filename]
    path = os.path.join(_brand_asset_dir(), filename)
    try:
        if not (os.path.exists(path) and os.path.getsize(path) > 0):
            r = requests.get(url, timeout=(10, 60), stream=True)
            r.raise_for_status()
            tmp = path + ".part"
            size = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(65536):
                    size += len(chunk)
                    if size > 8 * 1024 * 1024:
                        raise ValueError("brand asset too large")
                    f.write(chunk)
            os.replace(tmp, path)
        with open(path, "rb") as f:
            data = f.read(8 * 1024 * 1024)
    except Exception as e:
        log.info("brand asset %s fetch failed (%s)", filename, type(e).__name__)
        return None
    if not data.startswith(magic):
        log.info("brand asset %s has unexpected format", filename)
        return None
    _BRAND_CACHE[filename] = data
    return data


def _gif_to_mp4(gif_bytes):
    """bot-loop.gif -> square silent MP4: Telegram's animated profile
    photo (InputProfilePhotoAnimated) accepts MPEG4 video (<=5s, square,
    up to 640x640), not GIF. The 640x360 loop is PADDED to a square
    (not cropped) so the icon wheel stays fully visible."""
    exe = _ffmpeg_exe()
    if not exe:
        return None
    try:
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "loop.gif")
            dst = os.path.join(d, "loop.mp4")
            with open(src, "wb") as f:
                f.write(gif_bytes)
            subprocess.run([exe, "-y", "-i", src, "-an", "-t", "5",
                            "-vf", "fps=30,scale=640:640:force_original_aspect_ratio=decrease,"
                                   "pad=640:640:(ow-iw)/2:(oh-ih)/2:black",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", dst],
                           check=True, capture_output=True, timeout=120)
            with open(dst, "rb") as f:
                return f.read() or None
    except Exception as e:
        log.info("brand gif->mp4 conversion failed (%s)", type(e).__name__)
        return None


def _png_to_jpeg(png_bytes):
    """Telegram static profile photos are JPG — convert the 192px logo."""
    try:
        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=92)
        return out.getvalue()
    except Exception as e:
        log.info("brand png->jpg conversion failed (%s)", type(e).__name__)
        return None


def _apply_bot_photo(target, bot_id):
    """Set the bot's profile photo from the official brand assets — once
    per bot (recorded in the meta table, never purged); afterwards an
    owner's manual change is never fought.

    Telegram gives a bot ONE profile photo, and that photo is exactly
    the big picture shown above the description on the bot info page
    ('What can this bot do?'). So the animated loop (bot-loop.gif
    converted to MP4) becomes the animated profile photo — it plays
    looped in the description picture, and its poster frame serves as
    the small avatar. The 192px logo remains the static fallback when
    the animation cannot be produced/applied. Every new webhook bot
    and restored bot goes through setup_bot_profile, so they all
    brand themselves the same way."""
    if not bot_id:
        return
    try:
        applied = store.get_meta("branding_photo") or {}
    except Exception:
        applied = {}
    if str(bot_id) in applied:
        return
    kind = None
    gif = _fetch_brand_asset(BRAND_GIF_URL, "bot-loop.gif", b"GIF8")
    if gif:
        mp4 = _gif_to_mp4(gif)
        if mp4:
            try:
                if target.set_my_profile_photo(types.InputProfilePhotoAnimated(
                        types.InputFile(io.BytesIO(mp4), "bot-loop.mp4"),
                        main_frame_timestamp=1.0)):
                    kind = "animated"
            except Exception as e:
                log.info("animated brand photo rejected (%s)", type(e).__name__)
    if kind is None:
        png = _fetch_brand_asset(BRAND_LOGO_URL, "icon-192.png", b"\x89PNG\r\n\x1a\n")
        jpg = _png_to_jpeg(png) if png else None
        if jpg:
            try:
                if target.set_my_profile_photo(types.InputProfilePhotoStatic(
                        types.InputFile(io.BytesIO(jpg), "logo.jpg"))):
                    kind = "static"
            except Exception as e:
                log.info("static brand photo rejected (%s)", type(e).__name__)
    if kind:
        applied[str(bot_id)] = kind
        try:
            store.set_meta("branding_photo", applied)
        except Exception:
            pass
        log.info("bot %s profile photo applied from brand assets (%s)", bot_id, kind)
    else:
        log.info("bot %s: brand profile photo not applied (assets unavailable)", bot_id)


def setup_bot_profile(real_bot=None):
    """Command menu + description in every language (description only if the owner hasn't set one).

    `real_bot` defaults to the main bot; extra webhook bots get the same profile.
    """
    target = real_bot or _MAIN_BOT
    if target is None:
        return
    for lang in LANGS:
        code = None if lang == "en" else lang  # English is the default for all other languages
        try:
            target.set_my_commands([
                types.BotCommand("search", t("cmd_search", lang)),
                types.BotCommand("lyrics", t("cmd_lyrics", lang)),
                types.BotCommand("lang", t("cmd_lang", lang)),
                types.BotCommand("help", t("cmd_help", lang)),
                types.BotCommand("circle", t("cmd_circle", lang)),
                types.BotCommand("sticker", t("cmd_sticker", lang)),
                types.BotCommand("gif", t("cmd_gif", lang)),
                types.BotCommand("qr", t("cmd_qr", lang)),
                types.BotCommand("info", t("cmd_info", lang)),
                types.BotCommand("slow", t("cmd_slow", lang)),
                types.BotCommand("nightcore", t("cmd_nightcore", lang)),
                types.BotCommand("bass", t("cmd_bass", lang)),
                types.BotCommand("roll", t("cmd_roll", lang)),
                types.BotCommand("coin", t("cmd_coin", lang)),
                types.BotCommand("cancel", t("cmd_cancel", lang)),
            ], language_code=code)
            desc = target.get_my_description(language_code=code).description or ""
            desc_changed = not desc.strip()
            if desc_changed:
                desc = t("bot_description", lang)
            if BRAND_SITE not in desc:
                branded = f"{desc.rstrip()}\n\n🌐 {BRAND_SITE}"
                if len(branded) <= 512:
                    desc, desc_changed = branded, True
            if desc_changed:
                target.set_my_description(desc, language_code=code)
            short = target.get_my_short_description(language_code=code).short_description or ""
            short_changed = not short.strip()
            if short_changed:
                short = t("bot_short_description", lang)
            if BRAND_SITE not in short:
                branded = f"{short.rstrip()} · 🌐 {BRAND_SITE}"
                if len(branded) <= 120:
                    short, short_changed = branded, True
            if short_changed:
                target.set_my_short_description(short, language_code=code)
        except Exception as e:
            log.warning("could not set bot profile (%s): %s", lang, e)
    # Official-site profile photo (animated brand loop, logo fallback) —
    # applied once per bot, then left alone (see _apply_bot_photo).
    try:
        _apply_bot_photo(target, target.get_me().id)
    except Exception as e:
        log.info("bot photo branding failed (%s)", type(e).__name__)


# ---------- maintenance mode ----------

def _maintenance_response(chat_id, user_id):
    """Send the maintenance hold message unless this user is an admin.

    Returns True when the update should be stopped (maintenance is on and the
    user is not an admin); otherwise False."""
    if not maintenance_enabled():
        return False
    if is_admin(user_id):
        return False
    if chat_id:
        try:
            bot.send_message(chat_id, t("maintenance_hold"), link_preview_options=NO_PREVIEW)
        except Exception:
            pass
    return True


# ---------- handlers ----------

def _register_handlers(real_bot):

    @real_bot.message_handler(commands=["start"])
    @localized
    @guarded
    def cmd_start(message):
        payload = message.text.partition(" ")[2].strip()
        chat_id = message.chat.id
        if payload.startswith("ly_"):
            try:
                tr = get_track(payload[3:])
                send_lyrics(chat_id, tr["artist"], tr["title"])
            except Exception:
                bot.send_message(chat_id, t("lyrics_none"))
            return
        if payload.startswith("sim_"):
            send_similar(chat_id, payload[4:])
            return
        if not saved_lang(message.from_user.id) and not detect_lang(message.from_user):
            # app language isn't uz/ru/en -> let the user pick first, the welcome follows the choice
            send_language_picker(chat_id, message.from_user)
            return
        with_effect(bot.send_message, chat_id, welcome_text(), reply_markup=help_menu_keyboard(),
                    effect=EFFECT_PARTY)

    @real_bot.message_handler(commands=["lang", "language"])
    @localized
    @guarded
    def cmd_lang(message):
        send_language_picker(message.chat.id, message.from_user)

    @real_bot.message_handler(commands=["help"])
    @localized
    @guarded
    def cmd_help(message):
        chat_id = message.chat.id
        # /help is an inline-keyboard menu: four section buttons, each opens
        # its own help text via callback_query (works in private and groups).
        try:
            bot.send_message(chat_id, help_section_text(None), reply_markup=help_menu_keyboard(),
                             link_preview_options=NO_PREVIEW)
        except Exception as e:
            log.info("help menu send failed (%s); using classic help", type(e).__name__)
            send_classic_help(chat_id)

    @real_bot.message_handler(commands=["search"])
    @localized
    @guarded
    def cmd_search(message):
        if _maintenance_response(message.chat.id, message.from_user.id):
            return
        query = message.text.partition(" ")[2].strip()
        if not query:
            bot.reply_to(message, t("search_usage"))
            return
        send_search(message.chat.id, query)

    @real_bot.message_handler(commands=["lyrics"])
    @localized
    @guarded
    def cmd_lyrics(message):
        query = message.text.partition(" ")[2].strip()
        replied = message.reply_to_message
        if not query and replied and replied.audio:
            send_lyrics(message.chat.id, replied.audio.performer or "", replied.audio.title or "",
                        reply_to=message.message_id)
            return
        if not query:
            bot.reply_to(message, t("lyrics_usage"))
            return
        send_lyrics(message.chat.id, query=query, reply_to=message.message_id)

    @real_bot.message_handler(commands=["circle"])
    @localized
    @guarded
    def cmd_circle(message):
        """Reply to a video with /circle → round video now. Bare /circle arms
        waiting mode: the NEXT video this user sends (within 5 minutes) is
        rounded instead of going to recognition. /cancel stops waiting."""
        replied = message.reply_to_message
        file_obj, kind = _reply_media(replied)
        if file_obj is not None and kind in ("video", "animation"):
            try:
                send_circle(message.chat.id, _telegram_media_bytes(file_obj.file_id),
                            reply_to=replied.message_id)
            except Exception as e:
                log.info("circle conversion failed (%s)", type(e).__name__)
                bot.reply_to(message, t("circle_failed"))
            return
        _arm_circle_wait(message.from_user.id)
        bot.reply_to(message, t("circle_wait"))

    @real_bot.message_handler(commands=["cancel"])
    @localized
    @guarded
    def cmd_cancel(message):
        _clear_circle_wait(message.from_user.id)
        bot.reply_to(message, t("cancelled"))

    @real_bot.message_handler(commands=["slow", "nightcore", "bass"])
    @localized
    @guarded
    def cmd_effect(message):
        effect = (message.text or "").partition(" ")[0].lstrip("/").split("@")[0].lower()
        run_audio_effect(message, effect if effect in ("slow", "nightcore", "bass") else "slow")

    @real_bot.message_handler(commands=["sticker"])
    @localized
    @guarded
    def cmd_sticker(message):
        run_sticker(message)

    @real_bot.message_handler(commands=["gif"])
    @localized
    @guarded
    def cmd_gif(message):
        run_gif(message)

    @real_bot.message_handler(commands=["info"])
    @localized
    @guarded
    def cmd_info(message):
        run_info(message)

    @real_bot.message_handler(commands=["qr"])
    @localized
    @guarded
    def cmd_qr(message):
        text = (message.text or "").partition(" ")[2].strip()
        if not text:
            bot.reply_to(message, t("qr_usage"))
            return
        try:
            png = _qr_png(text)
        except Exception as e:
            log.info("qr failed (%s)", type(e).__name__)
            bot.reply_to(message, t("qr_failed"))
            return
        buf = io.BytesIO(png)
        buf.name = "qr.png"
        bot.send_photo(message.chat.id, buf, reply_parameters=reply_params(message.message_id),
                       timeout=UPLOAD_TIMEOUT)

    @real_bot.message_handler(commands=["roll"])
    @localized
    @guarded
    def cmd_roll(message):
        try:
            bot.send_dice(message.chat.id, emoji="🎲",
                          reply_parameters=reply_params(message.message_id))
        except Exception:
            bot.reply_to(message, t("roll_result", n=random.randint(1, 6)))

    @real_bot.message_handler(commands=["coin"])
    @localized
    @guarded
    def cmd_coin(message):
        bot.reply_to(message, coin_flip())

    @real_bot.message_handler(commands=["cache"])
    @localized
    @guarded
    def cmd_cache(message):
        bot.send_message(message.chat.id, t("cache_entries", n=cache_size()))

    @real_bot.message_handler(commands=["admin"])
    @localized
    @guarded
    def cmd_admin(message):
        # Admin panel (ADMIN_IDS from the Space env). Non-admins get silence:
        # the bot does not advertise operator controls to ordinary users.
        if not is_admin(message.from_user.id):
            return
        bot.send_message(message.chat.id, _admin_panel_text(),
                         reply_markup=_admin_panel_keyboard(),
                         link_preview_options=NO_PREVIEW)

    @real_bot.message_handler(content_types=["audio", "voice", "video_note", "video"])
    @localized
    @guarded
    def on_audio(message):
        media = message.audio or message.voice or message.video_note or message.video
        # /circle waiting mode: this user's next VIDEO becomes a round video
        # note instead of being sent to recognition (one-shot, then disarm).
        if (message.video or message.video_note) and _consume_circle_wait(message.from_user.id):
            try:
                send_circle(message.chat.id, _telegram_media_bytes(media.file_id),
                            reply_to=message.message_id)
            except Exception as e:
                log.info("circle conversion failed (%s)", type(e).__name__)
                bot.reply_to(message, t("circle_failed"))
            return
        handle_identify(message, media.file_id, media.file_unique_id, media.file_size)

    @real_bot.message_handler(
        content_types=["document"],
        func=lambda m: (m.document.mime_type or "").startswith(("audio/", "video/")),
    )
    @localized
    @guarded
    def on_document(message):
        d = message.document
        if (d.mime_type or "").startswith("video/") and _consume_circle_wait(message.from_user.id):
            try:
                send_circle(message.chat.id, _telegram_media_bytes(d.file_id),
                            reply_to=message.message_id)
            except Exception as e:
                log.info("circle conversion failed (%s)", type(e).__name__)
                bot.reply_to(message, t("circle_failed"))
            return
        handle_identify(message, d.file_id, d.file_unique_id, d.file_size)

    @real_bot.message_handler(content_types=["text"])
    @localized
    @guarded
    def on_text(message):
        if _maintenance_response(message.chat.id, message.from_user.id):
            return
        if _consume_add_bot_token(message):  # admin pasted a new bot's token
            return
        if message.text.startswith("/"):
            bot.reply_to(message, t("unknown_command"))
            return
        if message.via_bot:  # an inline result the user just sent
            return
        url = find_url(message.text)
        if url:  # a link -> download the video / photos from it
            handle_link(message, url, user_id=message.from_user.id)
            return
        send_search(message.chat.id, message.text.strip())

    # ----- inline mode: @bot query in any chat -----

    @real_bot.inline_handler(func=lambda q: True)
    @localized
    @guarded
    def on_inline(query):
        if _maintenance_response(0, query.from_user.id):
            safe_answer_inline(query, [], cache_time=5)
            return
        text = query.query.strip()
        if len(text) < 2:
            safe_answer_inline(query, [], cache_time=5, button=types.InlineQueryResultsButton(
                t("inline_hint"), start_parameter="inline"))
            return
        try:
            tracks = search_tracks(text, limit=20)
        except Exception as e:
            log.warning("inline search failed (%s)", type(e).__name__)
            safe_answer_inline(query, [], cache_time=5)
            return
        # Strict inline filter: only downloadable tracks within the inline
        # length cap (INLINE_MAX_SECONDS, default 12 min) may be offered.
        tracks = [tr for tr in tracks if inline_eligible(tr)]
        results = []
        for tr in tracks:
            try:
                file_id = cache_get("tgfile2:" + tr["url"], ttl=None)
                if file_id:  # already uploaded once -> instant
                    results.append(types.InlineQueryResultCachedAudio(
                        id=f"c{tr['id']}", audio_file_id=file_id, caption=audio_caption(tr), parse_mode="HTML",
                        reply_markup=audio_keyboard(tr, inline=True)))
                else:
                    loading = types.InlineKeyboardMarkup()
                    loading.row(types.InlineKeyboardButton(t("btn_load_audio"), callback_data=f"il:{tr['id']}"))
                    results.append(types.InlineQueryResultArticle(
                        id=f"t{tr['id']}", title=tr["title"],
                        description=(f"{shorten(tr['artist'], 180)} · {format_duration(tr['duration'])}"
                                     + (" · YouTube" if tr.get("source") == "youtube" else "")),
                        thumbnail_url=(tr.get("cover") or "").replace("-t500x500.", "-t300x300.") or None,
                        input_message_content=types.InputTextMessageContent(
                            f"🎧 <b>{esc(tr['title'])}</b> — {esc(tr['artist'])}", parse_mode="HTML"),
                        reply_markup=loading))
            except Exception as e:  # one malformed result must not kill the whole answer
                log.info("inline result skipped (%s)", type(e).__name__)
        # is_personal: buttons are in the user's language, so don't share the cache between users
        safe_answer_inline(query, results, cache_time=60, is_personal=True,
                           button=types.InlineQueryResultsButton(t("inline_open_bot"), start_parameter="inline"))

    @real_bot.chosen_inline_handler(func=lambda r: True)
    @localized
    @guarded
    def on_inline_chosen(result):
        """Auto-replace the placeholder with the audio. Only arrives if /setinlinefeedback is on;
        otherwise the "▶ Load audio" button on the placeholder does the same job."""
        log.info("chosen inline result %s", result.result_id)
        if result.result_id.startswith("t") and result.inline_message_id:
            # Off the handler thread: the download+upload can take a minute, and
            # blocking here would delay every other update in this worker.
            SIDE_POOL.submit(fill_inline_message, result.result_id[1:], result.inline_message_id,
                             result.from_user.id)

    # ----- buttons -----

    @real_bot.callback_query_handler(func=lambda c: True)
    @localized
    @guarded
    def on_callback(call):
        kind, _, value = (call.data or "").partition(":")
        # Answer EVERY callback immediately (with retry): the download below can
        # take a minute, and answering only afterwards is what caused the
        # "query too old" / read-timeout errors in the logs.
        if kind in ("il", "dl", "fm", "ma", "vc", "fxs", "fxn", "fxb"):
            safe_answer_callback(call, t("loading"))
        elif kind == "sim":
            safe_answer_callback(call, t("loading"))
        else:
            safe_answer_callback(call)
        if kind == "il" and call.inline_message_id:
            # Off the handler thread so the worker stays free for other updates.
            SIDE_POOL.submit(fill_inline_message, value, call.inline_message_id, call.from_user.id)
            return
        if kind == "noop" or call.message is None:
            return
        chat_id, message_id = call.message.chat.id, call.message.message_id

        if kind == "langmenu":
            send_language_picker(chat_id, call.from_user)
            return
        if kind == "adm":
            _admin_panel_callback(call, chat_id, message_id, value)
            return
        if kind == "delbot":
            _admin_remove_bot_callback(call, chat_id, message_id, value)
            return
        if kind == "rebot":
            _admin_reconnect_bot_callback(call, chat_id, message_id, value)
            return
        if kind == "lang" and value in LANGS:
            cache_set(f"lang:{call.from_user.id}", value)
            set_lang(value)
            safe_answer_callback(call, t("lang_set"))
            try:
                bot.edit_message_text(t("lang_set"), chat_id, message_id)
            except apihelper.ApiTelegramException:
                pass
            with_effect(bot.send_message, chat_id, welcome_text(), reply_markup=help_menu_keyboard(),
                        effect=EFFECT_PARTY)
            return

        if kind == "help":
            show_help_section(call, value)
            return

        if kind == "ly":
            audio = call.message.audio
            if audio:
                send_lyrics(chat_id, audio.performer or "", audio.title or "", reply_to=message_id)
            return
        if kind == "sim":
            send_similar(chat_id, value)
            return
        if kind in ("fxs", "fxn", "fxb"):
            run_card_effect(chat_id, message_id,
                            {"fxs": "slow", "fxn": "nightcore", "fxb": "bass"}[kind], value)
            return
        if kind == "fm":
            find_music_in_post(call.message, value)
            return
        if kind == "ma":
            send_post_audio(call.message, value, user_id=call.from_user.id)
            return
        if kind == "vc":
            try:
                send_circle_for_key(chat_id, value, reply_to=message_id)
            except Exception as e:
                log.info("circle conversion failed (%s)", type(e).__name__)
                try:
                    bot.send_message(chat_id, t("circle_failed"),
                                     reply_parameters=reply_params(message_id))
                except Exception:
                    pass
            return

        session = _recall(chat_id, message_id)
        if session is None:
            safe_answer_callback(call, t("results_expired"), show_alert=True)
            return
        tracks, header = session["tracks"], session["header"]

        def redraw(page):
            if not tracks:
                _edit_text(chat_id, message_id, header + "\n\n" + t("no_tracks_left"))
                return
            text, kb = results_page(tracks, page, header)
            _edit_text(chat_id, message_id, text, kb)

        if kind == "pg":
            redraw(int(value))
        elif kind == "dl":
            try:
                idx = int(value)
            except ValueError:
                return
            if not 0 <= idx < len(tracks):
                safe_answer_callback(call, t("unknown_track"), show_alert=True)
                return
            track = tracks[idx]
            status = send_track(chat_id, track, user_id=call.from_user.id)
            if status == "protected":
                # Remove it from the list instead of sending an error message.
                if track in tracks:
                    tracks.remove(track)
                redraw(idx // TRACKS_PER_PAGE + 1)
                safe_answer_callback(call, t("protected_removed"), show_alert=True)


if _MAIN_BOT:
    _register_handlers(_MAIN_BOT)


# ---------- extra bots over one shared webhook ----------
# Admins (ADMIN_IDS Space secret) can attach more Telegram bots to this same
# process: /admin -> "Add bot" -> paste the new bot's token, and the bot
# validates it (getMe), registers the FULL main-bot handler set on it, sets
# its webhook (per-bot secret) and persists the token in the meta table
# (never purged by the kv retention sweep, never logged). Every extra bot
# is served by ONE Starlette app mounted at /tgw/<bot_id> and one shared
# dispatch pool — a new bot costs one TeleBot instance, nothing else, so
# the server does not strain no matter how many bots connect. The main bot
# keeps long-polling (its token stays in the Space env, never in the DB).

WEBHOOK_PUBLIC_URL = os.getenv("WEBHOOK_PUBLIC_URL", "").strip().rstrip("/")
_MULTIBOTS = {}    # bot_id int -> {"token", "username", "secret", "added_by", "ts"}
_EXTRA_BOTS = {}   # bot_id int -> TeleBot instance (webhook dispatch target)
_MULTIBOTS_LOCK = threading.Lock()
WEBHOOK_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="webhook")
_MULTIBOT_ALLOWED_UPDATES = ["message", "callback_query", "inline_query", "chosen_inline_result"]


def _webhook_base():
    """Public base URL for webhook registration (no trailing slash)."""
    if WEBHOOK_PUBLIC_URL:
        return WEBHOOK_PUBLIC_URL
    # HF Spaces: SPACE_ID is "namespace/name" and the public host is
    # "namespace-name.hf.space" (underscores become hyphens). Take the LAST
    # two segments so any prefix variant still derives the canonical host.
    parts = [p for p in os.getenv("SPACE_ID", "").strip().split("/") if p]
    if len(parts) >= 2:
        sub = f"{parts[-2]}-{parts[-1]}".replace("_", "-").lower()
        return f"https://{sub}.hf.space"
    return ""


def _webhook_url(bot_id):
    base = _webhook_base()
    return f"{base}/tgw/{bot_id}" if base else ""


def _make_extra_bot(token):
    # threaded=False: handlers run synchronously in the dispatch thread, so
    # the _current_bot context var set there reaches every shared helper.
    return telebot.TeleBot(token, parse_mode="HTML", threaded=False,
                           exception_handler=_LogExceptions())


def _save_multibots():
    with _MULTIBOTS_LOCK:
        store.set_meta("multibots", {str(k): v for k, v in _MULTIBOTS.items()})


def _load_multibots():
    raw = store.get_meta("multibots") or {}
    loaded = {}
    for key, entry in raw.items():
        try:
            loaded[int(key)] = entry
        except (TypeError, ValueError):
            continue
    with _MULTIBOTS_LOCK:
        _MULTIBOTS.clear()
        _MULTIBOTS.update(loaded)
    return loaded


def register_extra_bot(token, added_by=0):
    """Connect a new bot token: validate via getMe, register the full
    main-bot handler set, set its webhook (with a per-bot secret) and
    persist the token. Returns (bot_id, username); raises ValueError with a
    user-facing reason. The token itself is never logged."""
    token = (token or "").strip()
    if token == BOT_TOKEN:
        raise ValueError(t("adm_err_same"))
    if not _webhook_base():
        raise ValueError(t("adm_err_no_webhook_url"))
    instance = _make_extra_bot(token)
    try:
        me = instance.get_me()
    except Exception as e:
        log.info("extra bot token rejected (%s)", type(e).__name__)
        raise ValueError(t("adm_err_bad_token")) from None
    bot_id = me.id
    if _MAIN_BOT_ID is not None and bot_id == _MAIN_BOT_ID:
        raise ValueError(t("adm_err_same"))
    with _MULTIBOTS_LOCK:
        known = bot_id in _MULTIBOTS
    if known:
        raise ValueError(t("adm_err_exists"))
    secret = secrets.token_hex(16)
    _register_handlers(instance)
    instance.set_webhook(url=_webhook_url(bot_id), secret_token=secret,
                         drop_pending_updates=True, max_connections=40,
                         allowed_updates=_MULTIBOT_ALLOWED_UPDATES)
    entry = {"token": token, "username": me.username, "secret": secret,
             "added_by": added_by, "ts": int(time.time())}
    with _MULTIBOTS_LOCK:
        _MULTIBOTS[bot_id] = entry
        _EXTRA_BOTS[bot_id] = instance
    _save_multibots()
    _INST_USERNAMES[id(instance)] = me.username
    setup_bot_profile(instance)  # same commands/descriptions as the main bot
    # Verify Telegram actually stored OUR url (set_webhook accepts any URL —
    # a wrong host would fail silently at delivery time, so surface it here).
    try:
        info = instance.get_webhook_info()
        if (getattr(info, "url", "") or "") != _webhook_url(bot_id):
            log.warning("extra bot @%s webhook_info url mismatch: registered=%r",
                        me.username, getattr(info, "url", ""))
    except Exception as e:
        log.info("extra bot %s webhook_info check failed (%s)", bot_id, type(e).__name__)
    log.info("extra bot @%s (%s) connected via webhook", me.username, bot_id)
    return bot_id, me.username


def remove_extra_bot(bot_id):
    """Disconnect an extra bot: drop its webhook and forget the token.
    Returns the removed registry entry, or None when unknown."""
    with _MULTIBOTS_LOCK:
        entry = _MULTIBOTS.pop(bot_id, None)
        instance = _EXTRA_BOTS.pop(bot_id, None)
    if entry is None:
        return None
    _save_multibots()
    if instance is not None:
        try:
            instance.delete_webhook(drop_pending_updates=True)
        except Exception as e:
            log.info("extra bot webhook delete failed (%s)", type(e).__name__)
        _INST_USERNAMES.pop(id(instance), None)
    log.info("extra bot @%s (%s) disconnected", entry.get("username"), bot_id)
    return entry


def _restore_extra_bots():
    """Recreate every persisted extra bot and re-assert its webhook (cheap
    and idempotent; also repairs the URL after a Space rename/rebuild).
    A broken entry is skipped with a warning, never fatal to the main bot."""
    entries = _load_multibots()
    if not entries:
        return
    for bot_id, entry in sorted(entries.items()):
        try:
            instance = _make_extra_bot(entry["token"])
            me = instance.get_me()
            _register_handlers(instance)
            # Serve the endpoint FIRST, assert the webhook second: a Telegram
            # hiccup during set_webhook must not leave the bot answering 404.
            with _MULTIBOTS_LOCK:
                _EXTRA_BOTS[bot_id] = instance
            instance.set_webhook(url=_webhook_url(bot_id), secret_token=entry["secret"],
                                 drop_pending_updates=False, max_connections=40,
                                 allowed_updates=_MULTIBOT_ALLOWED_UPDATES)
            entry["username"] = me.username
            _INST_USERNAMES[id(instance)] = me.username
            setup_bot_profile(instance)  # commands/descriptions/brand photo, same as registration
            log.info("restored extra bot @%s (%s)", me.username, bot_id)
        except Exception as e:
            log.warning("extra bot %s restore failed (%s)", bot_id, type(e).__name__)
    _save_multibots()


def _dispatch_update(instance, update):
    """Run one webhook update on its bot: handlers execute in THIS thread
    (threaded=False), with _current_bot pointing at the right instance so
    all shared helpers answer through that bot's token."""
    token = _current_bot.set(instance)
    try:
        instance.process_new_updates([update])
    except Exception as e:
        log.info("extra bot update failed (%s)", type(e).__name__)
    finally:
        _current_bot.reset(token)


async def _webhook_endpoint(request):
    try:
        bot_id = int(request.path_params["bot_id"])
    except (KeyError, TypeError, ValueError):
        return Response(status_code=404)
    with _MULTIBOTS_LOCK:
        entry = _MULTIBOTS.get(bot_id)
        instance = _EXTRA_BOTS.get(bot_id)
    if entry is None or instance is None:
        return Response(status_code=404)
    if not hmac.compare_digest(request.headers.get("x-telegram-bot-api-secret-token", ""),
                               entry.get("secret", "")):
        return Response(status_code=403)
    try:
        update = telebot.types.Update.de_json((await request.body()).decode("utf-8"))
    except Exception:
        return Response(status_code=400)
    # Acknowledge immediately; the (potentially slow) handlers run on the
    # shared pool — Telegram never waits on a download.
    WEBHOOK_POOL.submit(_dispatch_update, instance, update)
    return Response(status_code=200)


async def _webhook_health(request):
    """GET /tgw/<bot_id> — browser-checkable reachability probe for admins
    (Telegram itself only ever POSTs). 200 when the bot is registered here."""
    try:
        bot_id = int(request.path_params["bot_id"])
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"ok": False}, status_code=404)
    with _MULTIBOTS_LOCK:
        entry = _MULTIBOTS.get(bot_id)
    if entry is None:
        return JSONResponse({"ok": False}, status_code=404)
    return JSONResponse({"ok": True, "bot": entry.get("username")})


def _reassert_webhook(bot_id):
    """Re-set one extra bot's webhook with its stored secret (idempotent).
    Used by the admin panel's Reconnect button when Telegram-side delivery
    reports errors. Returns False for unknown bots / missing instances."""
    with _MULTIBOTS_LOCK:
        entry = _MULTIBOTS.get(bot_id)
        instance = _EXTRA_BOTS.get(bot_id)
    if entry is None or instance is None:
        return False
    instance.set_webhook(url=_webhook_url(bot_id), secret_token=entry.get("secret", ""),
                         drop_pending_updates=False, max_connections=40,
                         allowed_updates=_MULTIBOT_ALLOWED_UPDATES)
    return True


def build_webhook_app():
    """One shared Starlette app serving every extra bot at /tgw/<bot_id>."""
    return Starlette(routes=[
        Route("/{bot_id}", _webhook_endpoint, methods=["POST"]),
        Route("/{bot_id}", _webhook_health, methods=["GET"]),
    ])


# ---------- in-chat admin panel (/admin) ----------

def _admin_panel_text():
    return t("adm_title")


def _admin_panel_keyboard():
    kb = types.InlineKeyboardMarkup()
    kb.row(types.InlineKeyboardButton(t("adm_status"), callback_data="adm:status"))
    kb.row(types.InlineKeyboardButton(t("adm_bots"), callback_data="adm:bots"),
           types.InlineKeyboardButton(t("adm_add"), callback_data="adm:add"))
    kb.row(types.InlineKeyboardButton(t("adm_webhook"), callback_data="adm:webhook"))
    return kb


def _admin_status_text():
    engines = " ".join(
        f"{name}={'✓' if path else '✗'}"
        for name, path in (("deno", _runtime_exe("deno")), ("node", _runtime_exe("node")),
                           ("ffmpeg", _ffmpeg_exe()), ("gallery-dl", _runtime_exe("gallery-dl"))))
    lines = [t("adm_status_header"),
             t("adm_main_bot", username=BOT_USERNAME or "—"),
             t("adm_extra_bots", n=len(_MULTIBOTS)),
             t("adm_cobalt", state=t("adm_on") if COBALT_API_URL else t("adm_off")),
             t("adm_cache", n=cache_size()),
             engines]
    return "\n".join(lines)


def _bots_list_text():
    lines = [t("adm_bots_header"), t("adm_main_bot", username=BOT_USERNAME or "—")]
    with _MULTIBOTS_LOCK:
        entries = sorted(_MULTIBOTS.items())
    for bot_id, entry in entries:
        lines.append(t("adm_bot_line", username=entry.get("username") or "?", bot_id=bot_id))
    if not entries:
        lines.append(t("adm_no_bots"))
    return "\n".join(lines)


def _bots_list_keyboard():
    kb = types.InlineKeyboardMarkup()
    with _MULTIBOTS_LOCK:
        entries = sorted(_MULTIBOTS.items())
    for bot_id, entry in entries:
        kb.row(types.InlineKeyboardButton(
            t("adm_remove", username=entry.get("username") or str(bot_id)),
            callback_data=f"delbot:{bot_id}"))
    kb.row(types.InlineKeyboardButton(t("adm_back"), callback_data="adm:menu"))
    return kb


def _fmt_epoch(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(ts)))
    except Exception:
        return "?"


def _webhook_info_text():
    """Webhook view with LIVE Telegram-side diagnostics per extra bot:
    the URL Telegram actually stored, its pending-update backlog and the
    last delivery error — the things that explain 'connected but silent'."""
    base = _webhook_base()
    lines = [t("adm_webhook_on", url=base) if base else t("adm_webhook_off")]
    with _MULTIBOTS_LOCK:
        entries = sorted(_MULTIBOTS.items())
        instances = dict(_EXTRA_BOTS)
    for bot_id, entry in entries:
        lines.append("")
        lines.append(t("adm_wh_bot_header", username=entry.get("username") or "?", bot_id=bot_id))
        instance = instances.get(bot_id)
        if instance is None:
            lines.append(t("adm_wh_down"))
            continue
        try:
            info = instance.get_webhook_info()
        except Exception as e:
            lines.append(t("adm_wh_check_failed", error=type(e).__name__))
            continue
        actual = getattr(info, "url", "") or ""
        expected = _webhook_url(bot_id)
        lines.append(t("adm_wh_url", url=actual or "—"))
        if expected and actual != expected:
            lines.append(t("adm_wh_mismatch", url=expected))
        lines.append(t("adm_wh_pending", n=getattr(info, "pending_update_count", 0)))
        err = getattr(info, "last_error_message", None)
        if err:
            lines.append(t("adm_wh_error", error=err,
                           date=_fmt_epoch(getattr(info, "last_error_date", None))))
        else:
            lines.append(t("adm_wh_delivery_ok"))
    return "\n".join(lines)


def _webhook_keyboard():
    kb = types.InlineKeyboardMarkup()
    with _MULTIBOTS_LOCK:
        entries = sorted(_MULTIBOTS.items())
    for bot_id, entry in entries:
        kb.row(types.InlineKeyboardButton(
            t("adm_wh_reconnect", username=entry.get("username") or str(bot_id)),
            callback_data=f"rebot:{bot_id}"))
    kb.row(types.InlineKeyboardButton(t("adm_wh_refresh"), callback_data="adm:webhook"),
           types.InlineKeyboardButton(t("adm_back"), callback_data="adm:menu"))
    return kb


def _admin_panel_callback(call, chat_id, message_id, value):
    if not is_admin(call.from_user.id):
        return
    if value == "add":
        cache_set(f"addbot_wait:{call.from_user.id}", 1)
        text, markup = t("adm_send_token"), None
    elif value == "status":
        text, markup = _admin_status_text(), _admin_panel_keyboard()
    elif value == "bots":
        text, markup = _bots_list_text(), _bots_list_keyboard()
    elif value == "webhook":
        text, markup = _webhook_info_text(), _webhook_keyboard()
    else:
        text, markup = _admin_panel_text(), _admin_panel_keyboard()
    try:
        bot.edit_message_text(text, chat_id, message_id, reply_markup=markup,
                              link_preview_options=NO_PREVIEW)
    except Exception:
        pass


def _admin_remove_bot_callback(call, chat_id, message_id, value):
    if not is_admin(call.from_user.id):
        return
    try:
        bot_id = int(value)
    except (TypeError, ValueError):
        return
    entry = remove_extra_bot(bot_id)
    status = (t("adm_removed", username=(entry or {}).get("username") or str(bot_id))
              if entry else t("adm_not_found"))
    try:
        bot.edit_message_text(f"{status}\n\n{_bots_list_text()}", chat_id, message_id,
                              reply_markup=_bots_list_keyboard(),
                              link_preview_options=NO_PREVIEW)
    except Exception:
        pass


def _admin_reconnect_bot_callback(call, chat_id, message_id, value):
    if not is_admin(call.from_user.id):
        return
    try:
        bot_id = int(value)
    except (TypeError, ValueError):
        return
    with _MULTIBOTS_LOCK:
        username = (_MULTIBOTS.get(bot_id) or {}).get("username") or str(bot_id)
    try:
        ok = _reassert_webhook(bot_id)
    except Exception as e:
        log.info("webhook reassert failed (%s)", type(e).__name__)
        ok = False
    status = t("adm_wh_reconnected", username=username) if ok else t("adm_not_found")
    try:
        bot.edit_message_text(f"{status}\n\n{_webhook_info_text()}", chat_id, message_id,
                              reply_markup=_webhook_keyboard(),
                              link_preview_options=NO_PREVIEW)
    except Exception:
        pass


def _consume_add_bot_token(message):
    """Admin 'Add bot' flow: the next text from that admin is the new bot's
    token. The token message is deleted, the token validated/connected, and
    the admin told the result. Returns True when consumed."""
    user_id = message.from_user.id
    if not is_admin(user_id):
        return False
    if not cache_get(f"addbot_wait:{user_id}", ttl=180):
        return False
    store.delete(f"addbot_wait:{user_id}")
    chat_id = message.chat.id
    try:
        bot.delete_message(chat_id, message.message_id)
    except Exception:
        pass  # best-effort hygiene; the token still works only for this bot
    m = re.search(r"\d{5,}:[A-Za-z0-9_-]{30,}", message.text or "")
    if not m:
        bot.send_message(chat_id, t("adm_err_bad_token"), link_preview_options=NO_PREVIEW)
        return True
    try:
        bot_id, username = register_extra_bot(m.group(0), added_by=user_id)
    except ValueError as e:
        bot.send_message(chat_id, str(e), link_preview_options=NO_PREVIEW)
        return True
    bot.send_message(chat_id, t("adm_added", username=username, bot_id=bot_id)
                     + "\n" + t("adm_wh_url", url=_webhook_url(bot_id)),
                     reply_markup=_admin_panel_keyboard(), link_preview_options=NO_PREVIEW)
    return True


def _close_all_connections():
    """Close every Telegram connection this process may hold.

    Called before each polling attempt and whenever Telegram answers 409
    Conflict: a stale long-poll getUpdates loop, a leftover webhook or a
    keep-alive HTTP session from a previous attempt is what makes Telegram
    answer 409 ("terminated by other getUpdates request; make sure that only
    one bot instance is running"), so a restart must start from a clean slate.
    """
    if not bot:
        return
    try:
        bot.stop_polling()
    except Exception:
        log.debug("stop_polling failed", exc_info=True)
    try:
        # stop_polling() latches a private flag telebot checks on the next
        # infinity_polling() entry — re-arm it so the restart can poll again.
        bot._TeleBot__stop_polling.clear()
    except Exception:
        pass
    try:
        # Drop any webhook and the pending-updates backlog (a webhook left by
        # a previous deployment also answers getUpdates with 409 Conflict).
        with_retry(lambda: bot.delete_webhook(drop_pending_updates=True),
                   attempts=2, log_ctx="deleteWebhook")
    except Exception:
        log.debug("delete_webhook failed", exc_info=True)
    try:
        # Close the shared keep-alive HTTP session to api.telegram.org so no
        # socket from the previous attempt can outlive this restart.
        previous = apihelper._get_req_session()
        apihelper._get_req_session(reset=True)
        previous.close()
    except Exception:
        pass


def run_bot():
    global bot_status, BOT_USERNAME, _MAIN_BOT_ID
    # Fetch the Rust media-probe binary in the background (one-time, into
    # the HF Bucket /data/bin); the Python header parser covers everything
    # until it lands — and forever if the download is unavailable.
    start_rust_download()
    while True:
        try:
            # Close every connection from the previous attempt FIRST — a stale
            # long-poll loop, webhook or session is what produces 409 Conflict
            # ("terminated by other getUpdates request").
            _close_all_connections()
            me = bot.get_me()
            BOT_USERNAME = me.username
            _MAIN_BOT_ID = getattr(me, "id", None)
            _INST_USERNAMES[id(_MAIN_BOT)] = me.username
            bot_status = f"✅ Telegram bot **@{me.username}** is running."
            log.info("🚀 Bot @%s started (long polling)", me.username)
            SIDE_POOL.submit(_restore_extra_bots)
            SIDE_POOL.submit(setup_bot_profile)
            SIDE_POOL.submit(setup_menu_button)
            bot.infinity_polling(timeout=30, long_polling_timeout=30, skip_pending=True,
                                allowed_updates=["message", "callback_query", "inline_query",
                                                 "chosen_inline_result"])
            if _POLL_CONFLICT.is_set():
                # _LogExceptions stopped the poller on 409: another instance
                # still owns getUpdates. Close everything again — webhook and
                # keep-alive sockets from the failed attempt must not survive —
                # then wait for it to go away instead of hammering Telegram.
                _POLL_CONFLICT.clear()
                _close_all_connections()
                bot_status = "⚠️ Telegram 409: another instance is polling this bot — retrying in 60 s."
                log.warning("Telegram 409 Conflict: another getUpdates instance is running; "
                            "closed all connections, retrying in 60 s")
                time.sleep(60)
                continue
        except apihelper.ApiTelegramException as e:
            error_code = (getattr(e, "result_json", None) or {}).get("error_code")
            if error_code == 409:
                # Another instance (old Space replica, second process) is polling.
                _close_all_connections()
                log.warning("Telegram 409 Conflict: another getUpdates instance is running; "
                            "closed all connections, retrying in 60 s")
                time.sleep(60)
                continue
            # 502 Bad Gateway storms from api.telegram.org: log concisely, no
            # traceback spam, and retry with backoff.
            hint = "" if TELEGRAM_API_URL else " Hugging Face blocks api.telegram.org — set the `TELEGRAM_API_URL` secret (see README)."
            bot_status = f"❌ Cannot reach Telegram: `{e}`.{hint}"
            log.warning("Telegram API error %s: %s; retrying", error_code, e)
        except requests.RequestException as e:
            log.warning("Telegram connection failed (%s); retrying in 15 s", type(e).__name__)
        except Exception as e:
            hint = "" if TELEGRAM_API_URL else " Hugging Face blocks api.telegram.org — set the `TELEGRAM_API_URL` secret (see README)."
            bot_status = f"❌ Cannot reach Telegram: `{e}`.{hint}"
            log.error("Telegram connection failed: %s", e)
        time.sleep(15)


# ==========================================
# GRADIO UI
# ==========================================


# The public page shows only a status placeholder: no search / identify tools on the web.
# The Telegram bot keeps running in the background.
PLACEHOLDER_HTML = """
<div style="min-height:70vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
            text-align:center;font-family:system-ui,sans-serif">
  <div style="font-size:64px">🚧</div>
  <h1 style="margin:12px 0 4px;font-size:32px">In deployment</h1>
  <p style="opacity:.6;margin:0">Please check back later.</p>
</div>
"""



# ---------- Mini App service bag ----------

def _public_track(track):
    """Sanitized, JSON-safe view used by the Mini App (never leaks tokens)."""
    if not track:
        return None
    return {
        "id": track.get("id"),
        "source": track.get("source"),
        "title": track.get("title") or track.get("name") or "Untitled",
        "artist": track.get("artist") or "Unknown artist",
        "duration": int(track.get("duration") or 0),
        "cover": track.get("cover"),
        "url": track.get("url"),
    }


def _miniapp_search(query, limit=20):
    limit = min(30, max(1, int(limit or 20)))
    tracks = search_tracks(query, limit)
    return [_public_track(t) for t in tracks if t]


def _miniapp_history(limit=8):
    with _tracks_lock:
        recent = list(_tracks.values())[-limit:]
    return [_public_track(t) for t in reversed(recent)]


def _miniapp_get_track(tid):
    try:
        track = get_track(tid)
    except Exception as e:
        log.info("miniapp get_track(%s) failed: %s", tid, e)
        return None
    return _public_track(track)


def _miniapp_stream_track(tid):
    track = get_track(tid)
    data, ext = download_audio(track)
    cover_job = SIDE_POOL.submit(fetch_cover, track.get("cover"))
    cover, thumb = cover_job.result()
    if not data:
        raise RuntimeError("empty audio")
    data = tag_audio(data, ext, track, cover)
    name = safe_filename(f"{track['artist']} - {track['title']}") + "." + ext
    return {"data": data, "ext": ext, "name": name}


def _miniapp_broadcast(text):
    """Send a message to every chat the bot has sent results to (best-effort)."""
    if not bot or not text:
        return {"sent": 0, "failed": 0}
    with _sessions_lock:
        chat_ids = {cid for cid, _ in _sessions}
    sent = failed = 0
    for cid in chat_ids:
        try:
            bot.send_message(cid, text, link_preview_options=NO_PREVIEW)
            sent += 1
        except Exception as e:
            failed += 1
            log.info("broadcast to %s failed (%s)", cid, type(e).__name__)
    return {"sent": sent, "failed": failed}


_SEARCH_KEY_PREFIXES = ("search7:", "ytsearch6:", "related2:", "searchm:")


def _miniapp_cache_clear(scope):
    scope = scope or "all"
    if scope == "search":
        try:
            deleted = store.delete_prefixes(_SEARCH_KEY_PREFIXES)
        except Exception as e:
            log.warning("search cache clear failed: %s", e)
            deleted = 0
        return {"deleted": deleted}
    try:
        deleted = store.delete_all()
    except Exception as e:
        log.warning("cache clear failed: %s", e)
        deleted = 0
    return {"deleted": deleted}


class MiniAppServices:
    @property
    def bot_token(self):
        return BOT_TOKEN

    @property
    def bot_username(self):
        return BOT_USERNAME or ""

    def is_admin(self, user_id):
        return is_admin(user_id)

    def maintenance(self):
        return maintenance_enabled()

    def set_maintenance(self, on):
        return set_maintenance(on)

    def search(self, query, limit=20):
        return _miniapp_search(query, limit)

    def get_track(self, tid):
        return _miniapp_get_track(tid)

    def history(self, limit=8):
        return _miniapp_history(limit)

    def stream_track(self, tid):
        return _miniapp_stream_track(tid)

    def status_snapshot(self):
        snap = _bot_status.get_status_snapshot()
        snap["active_jobs"] = _bot_status.active_jobs()
        return snap

    def cache_stats(self):
        return _cache_stats()

    def user_count(self):
        return _user_count()

    def recent_logs(self, n=60):
        return _logs(n)

    def broadcast(self, text):
        return _miniapp_broadcast(text)

    def cache_clear(self, scope):
        return _miniapp_cache_clear(scope)


def _build_parent_app():
    """ONE parent ASGI app owning the whole route table, served by our
    own uvicorn (the documented gr.mount_gradio_app pattern):

        /tgw/<bot_id>   extra-bots webhook receiver (POST + GET health)
        /miniapp/*      Telegram Mini App + its admin surface
        /*              Gradio placeholder UI (mounted LAST — its
                        catch-all must never shadow our POST routes)

    This replaces launch()-then-mount: on the Space, sub-apps mounted
    onto demo.app after launch() never reliably reached the served app
    (append-.mount() -> Telegram saw Gradio's 405; front-insert still
    did not deliver), so we stop depending on Gradio's launch internals
    entirely — route order here is explicit and version-proof."""
    routes = [Mount("/tgw", build_webhook_app(), name="tgw")]
    try:
        routes.append(Mount("/miniapp", build_miniapp_app(MiniAppServices()),
                            name="miniapp"))
    except Exception as e:
        log.error("Failed to build Mini App: %s", e)
    parent = Starlette(routes=routes)
    parent = gr.mount_gradio_app(parent, demo, path="/")
    log.info("HTTP parent app built: /tgw + /miniapp + Gradio (public base: %s)",
             _webhook_base() or "NOT SET — set WEBHOOK_PUBLIC_URL")
    return parent


def _serve_probe(port):
    """Real-HTTP probe a few seconds after boot: POST /tgw/__probe__ must
    answer 404 from OUR webhook app (unknown bot), GET / must answer 200.
    Logged loudly so Space logs show immediately whether the public
    routing inside the container is healthy."""
    time.sleep(3)
    try:
        r = requests.post(f"http://127.0.0.1:{port}/tgw/__probe__",
                          json={"update_id": 1}, timeout=15)
        log.info("serve probe: POST /tgw/__probe__ -> %s (404 = webhook app reachable)", r.status_code)
    except Exception as e:
        log.warning("serve probe /tgw failed (%s)", type(e).__name__)
    try:
        r = requests.get(f"http://127.0.0.1:{port}/", timeout=15)
        log.info("serve probe: GET / -> %s", r.status_code)
    except Exception as e:
        log.warning("serve probe / failed (%s)", type(e).__name__)


def _serve():
    """Serve the parent app with our own uvicorn on the Space port
    (GRADIO_SERVER_PORT/PORT envs honoured, default 7860)."""
    import uvicorn
    host = os.getenv("GRADIO_SERVER_NAME", "0.0.0.0")
    port = int(os.getenv("GRADIO_SERVER_PORT", os.getenv("PORT", "7860")))
    threading.Thread(target=_serve_probe, args=(port,), daemon=True,
                     name="serve-probe").start()
    log.info("serving HTTP parent app on %s:%s (uvicorn)", host, port)
    uvicorn.run(_build_parent_app(), host=host, port=port, log_level="warning")


with gr.Blocks(title="In deployment") as demo:
    gr.HTML(PLACEHOLDER_HTML)


if __name__ == "__main__":
    WARP_MANAGER.start()  # optional, asynchronous, and limited to YouTube yt-dlp requests
    SIDE_POOL.submit(sc_client_id)  # warm up so the first search is fast
    if bot:
        threading.Thread(target=run_bot, daemon=True, name="telegram-bot").start()
    # Serve everything (Gradio placeholder + Mini App + multi-bot webhook
    # receiver) from ONE parent app under our own uvicorn — see
    # _build_parent_app for why launch()-then-mount was abandoned.
    _serve()
