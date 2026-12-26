"""Kuyim/server configuration — every knob from environment variables.

Secrets (HF Space secrets / local env). Never hardcode values:

  KUYIM_API_TOKEN            shared secret the tgcloud bot sends as Bearer.
                            If unset, /api/* (except health) answers 503.
  YTDLP_COOKIE_FILE         path to a Netscape cookies.txt OR the jar text
                            itself (inline secret). Throwaway account only.
  SOUNDCLOUD_COOKIE         raw Cookie header for api-v2.soundcloud.com
                            (oauth_token is read from it).
  YOUTUBE_PROXY             http/https/socks5 proxy URL for YouTube only.
  POT_PROVIDER_URL          bgutil PO-token provider base URL, e.g.
                            http://127.0.0.1:4416 (default when the plugin
                            is installed and a provider answers there).
  BGUTIL_SERVER_CMD         optional full command to spawn a local bgutil
                            provider server (see app.py).
  TELEGRAM_API_URL          optional Bot API proxy base (HF blocks
                            api.telegram.org); enables file_id recognition.
  BOT_TOKEN                 bot token, only for the file_id fallback above.
  WARP_ENABLED=1            start the opt-in Cloudflare WARP egress.

Tuning (non-secret):
  YT_PLAYER_CLIENTS         comma list, default "mweb,tv,web_safari,android_vr"
  YOUTUBE_MUSIC_SEARCH=0    disable the music.youtube.com search leg
  SEARCH_WAIT_SECONDS       per-provider search deadline (default 10)
  KUYIM_CORE_BIN            path to a prebuilt rust core binary
  ADMIN_IDS                 unused by the server API (bot-side only); kept
                            out on purpose — the server has no admin surface.
"""

import os
from urllib.parse import urlparse


def _get(name, default=""):
    return os.getenv(name, default).strip()


def _get_bool(name, default=False):
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _get_int(name, default):
    try:
        return int(os.getenv(name, "") or default)
    except (TypeError, ValueError):
        return default


SAMPLE_RATE = 16000
RECOGNITION_WINDOW_SECONDS = 12
MAX_INPUT_SECONDS = 600
SEARCH_LIMIT = 30
SEARCH_CACHE_TTL = 30 * 60
SEARCH_WAIT_SECONDS = _get_int("SEARCH_WAIT_SECONDS", 10)
SC_SEARCH_PAGES = 3
UNAVAILABLE_TTL = 60 * 60
MIN_TRACK_SECONDS = 50
MAX_TRACK_SECONDS = 20 * 60
MAX_YOUTUBE_MUSIC_SECONDS = 10 * 60
INLINE_MAX_SECONDS = 12 * 60
# Bot path: tgcloud fetch caps a whole response at 30 MB, Telegram upload 50 MB.
BOT_MAX_BYTES = 28 * 1024 * 1024
MAX_UPLOAD_BYTES = 49 * 1024 * 1024

KUYIM_API_TOKEN = _get("KUYIM_API_TOKEN")
YTDLP_COOKIE_FILE = _get("YTDLP_COOKIE_FILE")
SOUNDCLOUD_COOKIE = _get("SOUNDCLOUD_COOKIE")
TELEGRAM_API_URL = _get("TELEGRAM_API_URL").rstrip("/")
BOT_TOKEN = _get("BOT_TOKEN")
POT_PROVIDER_URL = _get("POT_PROVIDER_URL", "http://127.0.0.1:4416").rstrip("/")
BGUTIL_SERVER_CMD = _get("BGUTIL_SERVER_CMD")
YOUTUBE_MUSIC_SEARCH = _get_bool("YOUTUBE_MUSIC_SEARCH", True)
WARP_ENABLED = _get_bool("WARP_ENABLED", False)

YT_PLAYER_CLIENTS = [c.strip() for c in _get("YT_PLAYER_CLIENTS", "mweb,tv,web_safari,android_vr").split(",") if c.strip()]

YOUTUBE_PROXY = _get("YOUTUBE_PROXY")
if YOUTUBE_PROXY:
    try:
        parsed = urlparse(YOUTUBE_PROXY)
        if (parsed.scheme not in ("http", "https", "socks5", "socks5h")
                or not parsed.hostname or not parsed.port or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("Invalid proxy")
    except ValueError:
        YOUTUBE_PROXY = ""
