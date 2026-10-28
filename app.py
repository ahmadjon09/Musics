"""Musics — Telegram music bot + Gradio UI, running on Hugging Face ZeroGPU.

* SoundCloud search and download (yt-dlp)
* Song identification from audio / voice messages (ShazamIO)
* GPU audio pre-processing for identification (`@spaces.GPU`, ZeroGPU)
* JSON file cache (search results, identifications, Telegram file_ids)
"""

# `spaces` must be imported before torch on ZeroGPU.
import spaces  # noqa: I001

import asyncio
import glob
import html
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import urljoin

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

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache.json")
CACHE_TTL = 24 * 60 * 60  # 24 hours

SAMPLE_RATE = 16000
RECOGNITION_WINDOW_SECONDS = 12
MAX_INPUT_SECONDS = 600
SEARCH_LIMIT = 20
TRACKS_PER_PAGE = 10
MAX_TRACK_SECONDS = 20 * 60
MAX_UPLOAD_BYTES = 49 * 1024 * 1024  # Telegram bots can send files up to 50 MB

# ==========================================
# FILE CACHE
# ==========================================

_cache_lock = threading.Lock()
try:
    with open(CACHE_FILE, encoding="utf-8") as f:
        _cache = json.load(f)
    log.info("📦 Loaded %d cache entries", len(_cache))
except (OSError, ValueError):
    _cache = {}


def _save_cache():
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE_FILE)


def cache_get(key, ttl=CACHE_TTL):
    with _cache_lock:
        item = _cache.get(key)
    if item and (ttl is None or time.time() - item["t"] < ttl):
        return item["v"]
    return None


_cache_dirty = threading.Event()


def _cache_saver():
    while True:
        _cache_dirty.wait()
        time.sleep(3)  # batch writes
        _cache_dirty.clear()
        with _cache_lock:
            try:
                _save_cache()
            except OSError as e:
                log.warning("Failed to save cache: %s", e)


threading.Thread(target=_cache_saver, daemon=True, name="cache-saver").start()


def cache_set(key, value):
    with _cache_lock:
        _cache[key] = {"v": value, "t": time.time()}
    _cache_dirty.set()


def cache_size():
    with _cache_lock:
        return len(_cache)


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
http.mount("https://", requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=64, max_retries=2))
SEGMENT_POOL = ThreadPoolExecutor(max_workers=24, thread_name_prefix="segment")
SIDE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="side")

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


def sc_get(url, **params):
    for attempt in range(2):
        params["client_id"] = sc_client_id(refresh=attempt == 1)
        r = http.get(url, params=params, timeout=15)
        if r.status_code in (401, 403) and attempt == 0:
            continue  # client_id expired
        r.raise_for_status()
        return r.json()


def format_duration(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def split_artist_title(raw_title, uploader, artists=None):
    """'Artist - Song' -> ('Artist', 'Song'); falls back to the uploader name."""
    title = " ".join((raw_title or "").split()) or "Unknown title"
    artist = ", ".join(artists) if artists else ""
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", title)
    if m:
        if not artist:
            return m.group(1), m.group(2)
        if m.group(1).lower() == artist.lower():
            return artist, m.group(2)
    return artist or uploader or "Unknown artist", title


def _is_usable(t):
    proto = t["protocol"]
    return not (
        t["snipped"] or proto.startswith(("ctr-", "cbc-")) or "encrypted" in proto
        or "/encrypted-hls" in t["url"] or t["preset"].startswith(("abr", "opus"))
        or "opus" in t["mime"]
    )


def pick_transcoding(transcodings):
    """MP3 first (no ffmpeg needed at all), then AAC (only a fast remux)."""
    def rank(t):
        mp3 = "mpeg" in t["mime"] or t["preset"].startswith("mp3")
        progressive = t["protocol"] == "progressive"
        return (0 if mp3 else 1, 0 if progressive else 1, 0 if "160" in t["preset"] else 1)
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
        "name": " ".join((item.get("title") or "Unknown title").split()),
        "title": title,
        "artist": artist,
        "duration": int((item.get("duration") or 0) / 1000),
        "cover": re.sub(r"-[0-9a-z]+\.(jpg|png)$", r"-t500x500.\1", art) if art else None,
        "url": item.get("permalink_url"),
        "auth": item.get("track_authorization"),
        "transcodings": transcodings,
    }


class ProtectedTrackError(Exception):
    """Track is DRM-protected, preview-only (Go+) or blocked — it cannot be downloaded."""


def mark_protected(url):
    cache_set("protected:" + url, True)


def is_downloadable(track):
    return bool(pick_transcoding(track.get("transcodings") or [])) and not cache_get(
        "protected:" + track["url"], ttl=None)


def _tracks_from_collection(collection):
    tracks = [
        track_from_api(i) for i in collection or []
        if i.get("permalink_url") and i.get("policy") != "BLOCK"
    ]
    # Hide DRM-protected / preview-only tracks: the user never sees what can't be sent.
    return [t for t in tracks if is_downloadable(t)]


def _search_api(query, limit):
    # Ask for more than we show, because protected tracks are filtered out.
    data = sc_get(f"{SC_API}/search/tracks", q=query, limit=limit * 2, offset=0, app_locale="en")
    return _tracks_from_collection(data.get("collection"))[:limit]


def _search_ytdlp(query, limit):
    """Fallback: same API request, but with yt-dlp's client_id handling."""
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
        ie = ydl.get_info_extractor("SoundcloudSearch")
        ie.initialize()
        data = ie._call_api(f"{SC_API}/search/tracks", query, query={
            "q": query, "limit": limit * 2, "offset": 0, "app_locale": "en"})
    return _tracks_from_collection(data.get("collection"))[:limit]


def search_soundcloud(query, limit=SEARCH_LIMIT):
    query = " ".join(query.split())
    key = "search5:" + query.lower()
    cached = cache_get(key)
    if cached is not None:
        return remember_tracks([t for t in cached if is_downloadable(t)])
    try:
        tracks = _search_api(query, limit)
    except Exception as e:
        log.warning("SoundCloud API search failed (%s), falling back to yt-dlp", e)
        tracks = _search_ytdlp(query, limit)
    cache_set(key, tracks)
    return remember_tracks(tracks)


@contextmanager
def ram_tempdir():
    """Temporary directory in RAM (/dev/shm) when available."""
    base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
    with tempfile.TemporaryDirectory(dir=base) as d:
        yield d


def fetch_bytes(url):
    r = http.get(url, timeout=30)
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


def download_audio_direct(track):
    """Return (audio_bytes, ext) using the SoundCloud API and parallel HLS download."""
    t = pick_transcoding(track.get("transcodings") or [])
    if not t:
        raise ProtectedTrackError("No downloadable stream")
    params = {"track_authorization": track["auth"]} if track.get("auth") else {}
    stream_url = sc_get(t["url"], **params)["url"]
    is_mp3 = "mpeg" in t["mime"] or t["preset"].startswith("mp3")
    if t["protocol"] == "progressive":
        data = fetch_bytes(stream_url)
    else:
        init, segments = parse_m3u8(http.get(stream_url, timeout=15).text, stream_url)
        parts = list(SEGMENT_POOL.map(fetch_bytes, ([init] if init else []) + segments))
        if is_mp3:
            parts = [clean_mp3_segment(p) for p in parts]
        data = b"".join(parts)
    if is_mp3:
        return data, "mp3"  # MP3 segments simply concatenate into a valid MP3
    return remux_to_m4a(data), "m4a"


def download_audio_ytdlp(url):
    with ram_tempdir() as d:
        opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "bestaudio[ext=mp3]/bestaudio[ext=m4a]/bestaudio",
            "outtmpl": os.path.join(d, "%(id)s.%(ext)s"), "max_filesize": MAX_UPLOAD_BYTES,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
        files = sorted(glob.glob(os.path.join(d, "*")))
        if not files:
            raise RuntimeError("Download failed")
        path = files[0]
        ext = path.rsplit(".", 1)[-1].lower()
        with open(path, "rb") as f:
            data = f.read()
    if ext not in ("mp3", "m4a"):
        data, ext = remux_to_m4a(data), "m4a"
    return data, ext


def download_audio(track):
    try:
        return download_audio_direct(track)
    except ProtectedTrackError:
        raise
    except Exception as e:
        log.warning("direct download failed (%s), falling back to yt-dlp", e)
    try:
        return download_audio_ytdlp(track["url"])
    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        if "DRM" in msg or "geo restrict" in msg.lower() or "not available" in msg.lower():
            raise ProtectedTrackError(msg) from e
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

_tracks = OrderedDict()  # SoundCloud id -> track (for inline mode, deep links, "Similar")
_tracks_lock = threading.Lock()


def remember_tracks(tracks):
    with _tracks_lock:
        for t in tracks:
            if t.get("id"):
                _tracks[t["id"]] = t
                _tracks.move_to_end(t["id"])
        while len(_tracks) > 5000:
            _tracks.popitem(last=False)
    return tracks


def get_track(track_id):
    with _tracks_lock:
        track = _tracks.get(track_id)
    if track is None:
        track = track_from_api(sc_get(f"{SC_API}/tracks/{track_id}"))
        remember_tracks([track])
    return track


def related_tracks(track_id, limit=SEARCH_LIMIT):
    key = "related:" + track_id
    cached = cache_get(key)
    if cached is None:
        data = sc_get(f"{SC_API}/tracks/{track_id}/related", limit=limit * 2, offset=0)
        cached = _tracks_from_collection(data.get("collection"))[:limit]
        cache_set(key, cached)
    return remember_tracks([t for t in cached if is_downloadable(t)])


LRCLIB_HEADERS = {"User-Agent": "Musics Telegram bot (https://github.com/ahmadjon09/Musics)",
                  "Origin": None, "Referer": None}


def fetch_lyrics(artist="", title="", query=""):
    """Plain lyrics from lrclib.net (free, no API key). Returns (lyrics, artist, title) or None."""
    key = "lyrics:" + (query or f"{artist}|{title}").lower()
    cached = cache_get(key, ttl=7 * CACHE_TTL)
    if cached is not None:
        return tuple(cached) if cached else None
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
            found = (hit["plainLyrics"].strip(), hit.get("artistName") or artist, hit.get("trackName") or title)
            break
    cache_set(key, list(found) if found else [])
    return found


# ==========================================
# AUDIO + ZeroGPU PRE-PROCESSING
# ==========================================


def decode_audio(path):
    """Decode any audio/video file to mono 16 kHz float32 samples with ffmpeg."""
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-i", path, "-t", str(MAX_INPUT_SECONDS),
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


async def _shazam(wav):
    async with Shazam() as shazam:
        return await shazam.recognize(wav)


def identify(path, use_gpu=True):
    """Return {"title", "artist", "url", "cover"} or None if nothing matched."""
    samples = decode_audio(path)
    if samples.size < SAMPLE_RATE * 2:
        raise ValueError("Audio is too short (need at least 2 seconds).")
    samples = enhance(samples, use_gpu)
    result = asyncio.run(_shazam(to_wav_bytes(samples)))
    track = result.get("track")
    if not track:
        return None
    meta = {m.get("title"): m.get("text") for sec in track.get("sections") or []
            for m in sec.get("metadata") or [] if m.get("title")}
    return {
        "title": track.get("title") or "Unknown title",
        "artist": track.get("subtitle") or "Unknown artist",
        "url": track.get("url"),
        "cover": (track.get("images") or {}).get("coverarthq") or (track.get("images") or {}).get("coverart"),
        "album": meta.get("Album"),
        "released": meta.get("Released"),
        "genre": (track.get("genres") or {}).get("primary"),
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
        log.error("handler error", exc_info=exception)
        return True


bot = (telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", num_threads=16, exception_handler=_LogExceptions())
       if BOT_TOKEN else None)
bot_status = "⚠️ `BOT_TOKEN` secret is not set — Telegram bot is disabled."
BOT_USERNAME = ""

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
    return html.escape(str(text or ""))


def shorten(text, limit=42):
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def safe_filename(name):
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


def start_link(payload):
    return f"https://t.me/{BOT_USERNAME}?start={payload}"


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


def audio_keyboard(track, inline=False):
    """Buttons under every audio: Lyrics · Similar · Share."""
    kb = types.InlineKeyboardMarkup()
    tid = track.get("id")
    share = SwitchInlineButton("↗ Share", f"{track['artist']} {track['title']}"[:200])
    if inline:
        # Inline messages live in other chats, so these open the bot instead.
        row = [types.InlineKeyboardButton("Lyrics", url=start_link(f"ly_{tid}"))]
        if tid:
            row.append(types.InlineKeyboardButton("Similar", url=start_link(f"sim_{tid}")))
        kb.row(*row)
    else:
        row = [types.InlineKeyboardButton("Lyrics", callback_data="ly")]
        if tid:
            row.append(types.InlineKeyboardButton("Similar", callback_data=f"sim:{tid}"))
        kb.row(*row)
    kb.row(share)
    return kb


def results_page(tracks, page, header=""):
    pages = max(1, -(-len(tracks) // TRACKS_PER_PAGE))
    page = min(max(page, 1), pages)
    start = (page - 1) * TRACKS_PER_PAGE
    count = f"{len(tracks)} track" + ("s" if len(tracks) != 1 else "")
    lines = [header.rstrip(), f"<i>{count}</i>", ""]
    for i, t in enumerate(tracks[start:start + TRACKS_PER_PAGE], start + 1):
        lines.append(
            f"<code>{i:02d}</code>  <b>{esc(shorten(t['title']))}</b> — {esc(shorten(t['artist'], 28))}"
            f"  <i>{format_duration(t['duration'])}</i>"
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


def send_results(chat_id, tracks, header, effect=None, empty_text="Nothing found."):
    if not tracks:
        bot.send_message(chat_id, empty_text)
        return
    text, kb = results_page(tracks, 1, header)
    msg = with_effect(bot.send_message, chat_id, text, reply_markup=kb, link_preview_options=NO_PREVIEW,
                      effect=effect)
    _remember(chat_id, msg.message_id, tracks, header)


def send_search(chat_id, query, header=None, effect=None):
    header = header or f"🎧 <b>{esc(query)}</b>"
    try:
        with chat_action(chat_id, "typing"):
            tracks = search_soundcloud(query)
    except Exception:
        log.exception("search failed")
        bot.send_message(chat_id, "Search failed. Please try again later.")
        return
    send_results(chat_id, tracks, header, effect=effect, empty_text=f"Nothing found for <b>{esc(query)}</b>.")


def send_similar(chat_id, track_id):
    try:
        with chat_action(chat_id, "typing"):
            base = get_track(track_id)
            tracks = related_tracks(track_id)
    except Exception:
        log.exception("related failed")
        bot.send_message(chat_id, "Could not load similar tracks.")
        return
    header = f"🔁 <b>Similar to</b> {esc(base['title'])} — {esc(base['artist'])}"
    send_results(chat_id, tracks, header, empty_text="No similar tracks found.")


def send_lyrics(chat_id, artist="", title="", query="", reply_to=None):
    with chat_action(chat_id, "typing"):
        found = fetch_lyrics(artist, title, query)
    if not found:
        bot.send_message(chat_id, "Lyrics not found for this track.",
                         reply_parameters=types.ReplyParameters(reply_to, allow_sending_without_reply=True)
                         if reply_to else None)
        return
    lyrics, artist, title = found
    head = f"📝 <b>{esc(title)}</b> — {esc(artist)}\n"
    body = esc(lyrics)
    if len(body) > 3900 - len(head):
        body = body[: 3900 - len(head)].rsplit("\n", 1)[0] + "\n…"
    bot.send_message(
        chat_id, f"{head}<blockquote expandable>{body}</blockquote>",
        reply_parameters=types.ReplyParameters(reply_to, allow_sending_without_reply=True) if reply_to else None,
    )


# ---------- sending audio ----------

def upload_track(track, chat_id, reply_markup=None, disable_notification=False):
    """Download into RAM and upload to `chat_id`. Returns the sent Message."""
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
    msg = bot.send_audio(
        chat_id, audio, title=track["title"], performer=track["artist"],
        duration=track["duration"] or None, thumbnail=thumb, caption=audio_caption(track),
        reply_markup=reply_markup, disable_notification=disable_notification,
    )
    if msg.audio:
        cache_set("tgfile2:" + track["url"], msg.audio.file_id)
    return msg


def send_track(chat_id, track):
    """Send the track. Returns "ok", "protected" or "error"."""
    kb = audio_keyboard(track)
    cached_id = cache_get("tgfile2:" + track["url"], ttl=None)
    if cached_id:
        try:
            bot.send_audio(chat_id, cached_id, caption=audio_caption(track), reply_markup=kb)
            return "ok"
        except Exception:
            log.info("cached file_id expired, downloading again")

    started = time.monotonic()
    try:
        with chat_action(chat_id, "upload_document"):
            upload_track(track, chat_id, reply_markup=kb)
        log.info("sent %s in %.1fs", track["url"], time.monotonic() - started)
        return "ok"
    except ProtectedTrackError as e:
        log.info("protected track %s: %s", track["url"], e)
        mark_protected(track["url"])
        return "protected"
    except Exception:
        log.exception("download failed")
        bot.send_message(chat_id, "Could not download this track. Please try another one.")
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
    try:
        track = get_track(track_id)
        file_id = file_id_for_inline(track, user_id)
        bot.edit_message_media(
            types.InputMediaAudio(file_id, caption=audio_caption(track), parse_mode="HTML"),
            inline_message_id=inline_message_id, reply_markup=audio_keyboard(track, inline=True))
    except Exception as e:
        log.warning("inline upload failed: %s", e)
        if isinstance(e, ProtectedTrackError):
            text = "This track is protected and can't be sent."
        elif not STORAGE_CHAT_ID and ("403" in str(e) or "chat not found" in str(e)):
            text = f"Open @{BOT_USERNAME} and press Start once, then try again."
        else:
            text = "Couldn't load this track."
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
    details = [(k, result.get(k.lower())) for k in ("Album", "Released", "Genre")]
    details = [f"{k}: {esc(v)}" for k, v in details if v]
    if details:
        lines.append("<blockquote>" + "\n".join(details) + "</blockquote>")
    return "\n".join(lines)


def handle_identify(message, file_id, file_unique_id, file_size):
    chat_id = message.chat.id
    cached = cache_get("shazam:" + file_unique_id)
    if cached is None:
        if file_size and file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "This file is too big — bots can download up to 20 MB.")
            return
        react(chat_id, message.message_id, "👀")
        try:
            with chat_action(chat_id, "typing"), ram_tempdir() as d:
                path = os.path.join(d, "input")
                with open(path, "wb") as f:
                    f.write(bot.download_file(bot.get_file(file_id).file_path))
                result = identify(path, use_gpu=BOT_USE_GPU)
        except Exception:
            log.exception("identify failed")
            react(chat_id, message.message_id, None)
            bot.reply_to(message, "Could not process this audio. Please try another recording.")
            return
        cached = result or {}
        cache_set("shazam:" + file_unique_id, cached)

    if not cached:
        react(chat_id, message.message_id, "🤔")
        bot.reply_to(message, "Couldn't recognise this one. Try a longer or clearer recording.")
        return

    react(chat_id, message.message_id, "🔥")
    card = shazam_card(cached)
    reply = types.ReplyParameters(message.message_id, allow_sending_without_reply=True)
    try:
        if cached.get("cover"):
            with_effect(bot.send_photo, chat_id, cached["cover"], caption=card, reply_parameters=reply,
                        effect=EFFECT_FIRE)
        else:
            with_effect(bot.send_message, chat_id, card, reply_parameters=reply, effect=EFFECT_FIRE)
    except Exception:
        bot.send_message(chat_id, card)
    send_search(chat_id, f"{cached['artist']} {cached['title']}",
                header=f"🎧 <b>{esc(cached['title'])}</b> — {esc(cached['artist'])}")


# ---------- texts ----------

def welcome_text():
    return (
        "<b>Hi! I'm your music assistant.</b>\n\n"
        "Send me a <b>song or artist name</b> and I'll find it.\n"
        "Send a <b>voice message</b> or audio and I'll tell you what's playing.\n\n"
        "Open /help to see everything I can do."
    )


def help_text():
    me = f"@{BOT_USERNAME}" if BOT_USERNAME else "the bot"
    return (
        "<b>📖 Help</b>\n\n"
        "<b>🔎 Search</b>\n"
        "Send a song or artist name — or use /search <i>query</i>. "
        "Tap a number to get the track with cover art.\n\n"
        "<b>🎙 Recognise a song</b>\n"
        "Send a voice message, audio file or video note. "
        "I'll show the song, album and year, then the full track.\n\n"
        "<b>💬 Inline mode</b>\n"
        f"In any chat type <code>{esc(me)} song name</code> and pick a track — "
        "it's sent right there, no need to leave the conversation.\n\n"
        "<b>🎵 Under every track</b>\n"
        "<b>Lyrics</b> — full song text\n"
        "<b>Similar</b> — tracks with the same vibe\n"
        "<b>Share</b> — send it to a friend\n\n"
        "<b>Commands</b>\n"
        "/search <i>query</i> — find music\n"
        "/lyrics <i>song</i> — get lyrics\n"
        "/help — this page\n"
        "<blockquote expandable><b>Tips</b>\n"
        "• Artist + title gives the most accurate results: <i>Adele Hello</i>\n"
        "• For recognition, 5–15 seconds of clear sound is enough\n"
        "• Tracks you've already received come back instantly\n"
        "• Protected tracks that can't be sent are hidden automatically</blockquote>"
    )


def help_keyboard():
    kb = types.InlineKeyboardMarkup()
    kb.row(SwitchInlineButton("🔎 Try inline search", current_chat=True))
    kb.row(SwitchInlineButton("↗ Share the bot"))
    return kb


def setup_bot_profile():
    """Command menu + description (description only if the owner hasn't set one)."""
    try:
        bot.set_my_commands([
            types.BotCommand("search", "Find music"),
            types.BotCommand("lyrics", "Get song lyrics"),
            types.BotCommand("help", "What I can do"),
        ])
        if not (bot.get_my_description().description or "").strip():
            bot.set_my_description(
                "Find any song by name, recognise music from a voice message, read lyrics "
                "and share tracks in any chat with inline mode.")
        if not (bot.get_my_short_description().short_description or "").strip():
            bot.set_my_short_description("Search, recognise and share music. Lyrics included.")
    except Exception as e:
        log.warning("could not set bot profile: %s", e)


# ---------- handlers ----------

if bot:

    @bot.message_handler(commands=["start"])
    def cmd_start(message):
        payload = message.text.partition(" ")[2].strip()
        chat_id = message.chat.id
        if payload.startswith("ly_"):
            try:
                t = get_track(payload[3:])
                send_lyrics(chat_id, t["artist"], t["title"])
            except Exception:
                bot.send_message(chat_id, "Lyrics not found for this track.")
            return
        if payload.startswith("sim_"):
            send_similar(chat_id, payload[4:])
            return
        with_effect(bot.send_message, chat_id, welcome_text(), reply_markup=help_keyboard(), effect=EFFECT_PARTY)

    @bot.message_handler(commands=["help"])
    def cmd_help(message):
        bot.send_message(message.chat.id, help_text(), reply_markup=help_keyboard(),
                         link_preview_options=NO_PREVIEW)

    @bot.message_handler(commands=["search"])
    def cmd_search(message):
        query = message.text.partition(" ")[2].strip()
        if not query:
            bot.reply_to(message, "Send it like this: <code>/search Adele Hello</code>")
            return
        send_search(message.chat.id, query)

    @bot.message_handler(commands=["lyrics"])
    def cmd_lyrics(message):
        query = message.text.partition(" ")[2].strip()
        replied = message.reply_to_message
        if not query and replied and replied.audio:
            send_lyrics(message.chat.id, replied.audio.performer or "", replied.audio.title or "",
                        reply_to=message.message_id)
            return
        if not query:
            bot.reply_to(message, "Send it like this: <code>/lyrics Adele Hello</code>\n"
                                  "or reply <code>/lyrics</code> to a track.")
            return
        send_lyrics(message.chat.id, query=query, reply_to=message.message_id)

    @bot.message_handler(commands=["cache"])
    def cmd_cache(message):
        bot.send_message(message.chat.id, f"Cache entries: <b>{cache_size()}</b>")

    @bot.message_handler(content_types=["audio", "voice", "video_note"])
    def on_audio(message):
        media = message.audio or message.voice or message.video_note
        handle_identify(message, media.file_id, media.file_unique_id, media.file_size)

    @bot.message_handler(
        content_types=["document"],
        func=lambda m: (m.document.mime_type or "").startswith(("audio/", "video/")),
    )
    def on_document(message):
        d = message.document
        handle_identify(message, d.file_id, d.file_unique_id, d.file_size)

    @bot.message_handler(content_types=["text"])
    def on_text(message):
        if message.text.startswith("/"):
            bot.reply_to(message, "Unknown command — see /help")
            return
        if message.via_bot:  # an inline result the user just sent
            return
        send_search(message.chat.id, message.text.strip())

    # ----- inline mode: @bot query in any chat -----

    @bot.inline_handler(func=lambda q: True)
    def on_inline(query):
        text = query.query.strip()
        if len(text) < 2:
            bot.answer_inline_query(query.id, [], cache_time=5, button=types.InlineQueryResultsButton(
                "Type a song or artist name…", start_parameter="inline"))
            return
        try:
            tracks = search_soundcloud(text)[:20]
        except Exception:
            log.exception("inline search failed")
            bot.answer_inline_query(query.id, [], cache_time=5)
            return
        results = []
        for t in tracks:
            file_id = cache_get("tgfile2:" + t["url"], ttl=None)
            if file_id:  # already uploaded once -> instant
                results.append(types.InlineQueryResultCachedAudio(
                    id=f"c{t['id']}", audio_file_id=file_id, caption=audio_caption(t), parse_mode="HTML",
                    reply_markup=audio_keyboard(t, inline=True)))
            else:
                loading = types.InlineKeyboardMarkup()
                loading.row(types.InlineKeyboardButton("▶ Load audio", callback_data=f"il:{t['id']}"))
                results.append(types.InlineQueryResultArticle(
                    id=f"t{t['id']}", title=t["title"],
                    description=f"{t['artist']} · {format_duration(t['duration'])}",
                    thumbnail_url=(t.get("cover") or "").replace("-t500x500.", "-t300x300.") or None,
                    input_message_content=types.InputTextMessageContent(
                        f"🎧 <b>{esc(t['title'])}</b> — {esc(t['artist'])}", parse_mode="HTML"),
                    reply_markup=loading))
        bot.answer_inline_query(query.id, results, cache_time=60, button=types.InlineQueryResultsButton(
            "Open the bot", start_parameter="inline"))

    @bot.chosen_inline_handler(func=lambda r: True)
    def on_inline_chosen(result):
        """Auto-replace the placeholder with the audio. Only arrives if /setinlinefeedback is on;
        otherwise the "▶ Load audio" button on the placeholder does the same job."""
        log.info("chosen inline result %s", result.result_id)
        if result.result_id.startswith("t") and result.inline_message_id:
            fill_inline_message(result.result_id[1:], result.inline_message_id, result.from_user.id)

    # ----- buttons -----

    @bot.callback_query_handler(func=lambda c: True)
    def on_callback(call):
        kind, _, value = (call.data or "").partition(":")
        if kind == "il" and call.inline_message_id:
            bot.answer_callback_query(call.id, "Loading…")
            fill_inline_message(value, call.inline_message_id, call.from_user.id)
            return
        if kind == "noop" or call.message is None:
            bot.answer_callback_query(call.id)
            return
        chat_id, message_id = call.message.chat.id, call.message.message_id

        if kind == "ly":
            bot.answer_callback_query(call.id)
            audio = call.message.audio
            if audio:
                send_lyrics(chat_id, audio.performer or "", audio.title or "", reply_to=message_id)
            return
        if kind == "sim":
            bot.answer_callback_query(call.id)
            send_similar(chat_id, value)
            return

        session = _recall(chat_id, message_id)
        if session is None:
            bot.answer_callback_query(call.id, "These results expired. Search again.")
            return
        tracks, header = session["tracks"], session["header"]

        def redraw(page):
            if not tracks:
                bot.edit_message_text(header + "\n\nNo downloadable tracks left.", chat_id, message_id)
                return
            text, kb = results_page(tracks, page, header)
            try:
                bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, link_preview_options=NO_PREVIEW)
            except apihelper.ApiTelegramException as e:
                if "message is not modified" not in str(e):
                    raise

        if kind == "pg":
            bot.answer_callback_query(call.id)
            redraw(int(value))
        elif kind == "dl":
            idx = int(value)
            if not 0 <= idx < len(tracks):
                bot.answer_callback_query(call.id, "Unknown track")
                return
            track = tracks[idx]
            status = send_track(chat_id, track)
            if status == "protected":
                # Remove it from the list instead of sending an error message.
                if track in tracks:
                    tracks.remove(track)
                redraw(idx // TRACKS_PER_PAGE + 1)
                answer = "This track is protected and can't be downloaded. Removed from the list."
            else:
                answer = None
            try:
                bot.answer_callback_query(call.id, answer, show_alert=bool(answer))
            except apihelper.ApiTelegramException:
                pass  # query too old (very long download)
        else:
            bot.answer_callback_query(call.id)


def run_bot():
    global bot_status, BOT_USERNAME
    while True:
        try:
            me = bot.get_me()
            BOT_USERNAME = me.username
            bot_status = f"✅ Telegram bot **@{me.username}** is running."
            log.info("🚀 Bot @%s started (long polling)", me.username)
            SIDE_POOL.submit(setup_bot_profile)
            bot.infinity_polling(timeout=30, long_polling_timeout=30, skip_pending=True,
                                 allowed_updates=["message", "callback_query", "inline_query",
                                                  "chosen_inline_result"])
        except Exception as e:
            hint = "" if TELEGRAM_API_URL else " Hugging Face blocks api.telegram.org — set the `TELEGRAM_API_URL` secret (see README)."
            bot_status = f"❌ Cannot reach Telegram: `{e}`.{hint}"
            log.error("Telegram connection failed: %s", e)
        time.sleep(15)


# ==========================================
# GRADIO UI
# ==========================================


def ui_search(query):
    if not query or not query.strip():
        return "Type a song or artist name."
    try:
        tracks = search_soundcloud(query)
    except Exception as e:
        return f"❌ Search failed: {e}"
    if not tracks:
        return "Nothing found."
    rows = ["| # | Title | Duration |", "|---|---|---|"]
    for i, t in enumerate(tracks, 1):
        name = t["name"].replace("|", "\\|")
        rows.append(f"| {i} | [{name}]({t['url']}) | {format_duration(t['duration'])} |")
    return "\n".join(rows)


def ui_identify(audio_path):
    if not audio_path:
        return "Upload or record some audio first."
    try:
        result = identify(audio_path)
    except Exception as e:
        return f"❌ {e}"
    if not result:
        return "😕 Could not identify this track."
    md = f"### ✅ {result['artist']} — {result['title']}\n"
    if result.get("url"):
        md += f"\n[Open in Shazam]({result['url']})\n"
    if result.get("cover"):
        md += f"\n![cover]({result['cover']})\n"
    return md


with gr.Blocks(title="Musics") as demo:
    gr.Markdown("# 🎵 Musics\nTelegram music bot · SoundCloud search · Shazam identification · ZeroGPU")
    status_md = gr.Markdown()
    with gr.Tab("🔍 Search"):
        query_box = gr.Textbox(label="Song or artist", placeholder="e.g. Daft Punk Get Lucky")
        search_btn = gr.Button("Search", variant="primary")
        search_out = gr.Markdown()
        search_btn.click(ui_search, query_box, search_out)
        query_box.submit(ui_search, query_box, search_out)
    with gr.Tab("🎧 Identify"):
        audio_in = gr.Audio(sources=["upload", "microphone"], type="filepath", label="Audio")
        identify_btn = gr.Button("Identify", variant="primary")
        identify_out = gr.Markdown()
        identify_btn.click(ui_identify, audio_in, identify_out)
    demo.load(lambda: bot_status, None, status_md)


if __name__ == "__main__":
    SIDE_POOL.submit(sc_client_id)  # warm up so the first search is fast
    if bot:
        bot_status = "⏳ Connecting to Telegram…"
        threading.Thread(target=run_bot, daemon=True, name="telegram-bot").start()
    demo.launch()
