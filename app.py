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
import urllib.request
import wave
from collections import OrderedDict

from PIL import Image

import gradio as gr
import numpy as np
import telebot
import yt_dlp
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

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache.json")
CACHE_TTL = 24 * 60 * 60  # 24 hours

SAMPLE_RATE = 16000
RECOGNITION_WINDOW_SECONDS = 12
MAX_INPUT_SECONDS = 600
SEARCH_LIMIT = 20
TRACKS_PER_PAGE = 10
MAX_TRACK_SECONDS = 20 * 60
MAX_UPLOAD_BYTES = 49 * 1024 * 1024  # Telegram bots can send files up to 50 MB
SOURCE_NAME = "SoundCloud"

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


def cache_set(key, value):
    with _cache_lock:
        _cache[key] = {"v": value, "t": time.time()}
        try:
            _save_cache()
        except OSError as e:
            log.warning("Failed to save cache: %s", e)


def cache_size():
    with _cache_lock:
        return len(_cache)


# ==========================================
# SOUNDCLOUD (yt-dlp)
# ==========================================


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


def pick_cover(thumbnails):
    by_id = {t.get("id"): t.get("url") for t in thumbnails or [] if t.get("url")}
    for size in ("t500x500", "crop", "t300x300", "large"):
        if by_id.get(size):
            return by_id[size]
    return next(iter(by_id.values()), None)


def search_soundcloud(query, limit=SEARCH_LIMIT):
    query = " ".join(query.split())
    key = "search2:" + query.lower()
    cached = cache_get(key)
    if cached is not None:
        return cached

    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"scsearch{limit}:{query}", download=False)

    tracks = []
    for e in info.get("entries") or []:
        url = e.get("webpage_url")
        if not url:
            continue
        artist, title = split_artist_title(e.get("title"), e.get("uploader"), e.get("artists"))
        tracks.append(
            {
                "name": " ".join((e.get("title") or "Unknown title").split()),
                "title": title,
                "artist": artist,
                "duration": int(e.get("duration") or 0),
                "cover": pick_cover(e.get("thumbnails")),
                "url": url,
            }
        )
    cache_set(key, tracks)
    return tracks


def download_track(url, workdir):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bestaudio/best",
        "outtmpl": os.path.join(workdir, "%(id)s.%(ext)s"),
        "max_filesize": MAX_UPLOAD_BYTES,
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    files = sorted(glob.glob(os.path.join(workdir, "*.mp3"))) or sorted(glob.glob(os.path.join(workdir, "*")))
    if not files:
        raise RuntimeError("Download failed")
    return files[0], info


def fetch_cover(url, workdir):
    """Download album art; return (cover_jpg_path, telegram_thumb_bytes) or (None, None)."""
    if not url:
        return None, None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            img = Image.open(io.BytesIO(r.read())).convert("RGB")
    except Exception as e:
        log.warning("cover download failed: %s", e)
        return None, None
    cover_path = os.path.join(workdir, "cover.jpg")
    img.copy().resize((500, 500)).save(cover_path, "JPEG", quality=90)
    thumb = io.BytesIO()
    img.resize((320, 320)).save(thumb, "JPEG", quality=85)  # Telegram: JPEG, <=320px, <200 KB
    thumb.seek(0)
    thumb.name = "thumb.jpg"
    return cover_path, thumb


def tag_mp3(path, track, cover_path):
    """Write clean title/artist tags and embed the album art into the MP3."""
    out = path + ".tagged.mp3"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path]
    if cover_path:
        cmd += ["-i", cover_path, "-map", "0:a", "-map", "1:v", "-disposition:v", "attached_pic",
                "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    cmd += ["-c", "copy", "-id3v2_version", "3", "-map_metadata", "-1",
            "-metadata", f"title={track['title']}", "-metadata", f"artist={track['artist']}", out]
    try:
        subprocess.run(cmd, capture_output=True, check=True)
        return out
    except subprocess.CalledProcessError as e:
        log.warning("tagging failed: %s", e.stderr.decode(errors="ignore")[-300:])
        return path


def audio_caption(track):
    return f'Source: <a href="{html.escape(track["url"], quote=True)}">{SOURCE_NAME}</a>'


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


def enhance(samples):
    if torch is None:
        return samples
    try:
        return enhance_on_gpu(samples)
    except Exception as e:  # ZeroGPU quota / queue issues -> CPU fallback
        log.warning("GPU pre-processing failed (%s), using CPU", e)
        try:
            return _enhance(samples, "cpu")
        except Exception as e2:
            log.warning("CPU pre-processing failed (%s), using raw audio", e2)
            return samples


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


def identify(path):
    """Return {"title", "artist", "url", "cover"} or None if nothing matched."""
    samples = decode_audio(path)
    if samples.size < SAMPLE_RATE * 2:
        raise ValueError("Audio is too short (need at least 2 seconds).")
    samples = enhance(samples)
    result = asyncio.run(_shazam(to_wav_bytes(samples)))
    track = result.get("track")
    if not track:
        return None
    return {
        "title": track.get("title") or "Unknown title",
        "artist": track.get("subtitle") or "Unknown artist",
        "url": track.get("url"),
        "cover": (track.get("images") or {}).get("coverart"),
    }


# ==========================================
# TELEGRAM BOT
# ==========================================

if TELEGRAM_API_URL:
    apihelper.API_URL = TELEGRAM_API_URL + "/bot{0}/{1}"
    apihelper.FILE_URL = TELEGRAM_API_URL + "/file/bot{0}/{1}"

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", num_threads=4) if BOT_TOKEN else None
bot_status = "⚠️ `BOT_TOKEN` secret is not set — Telegram bot is disabled."

# results message (chat_id, message_id) -> tracks
_sessions = OrderedDict()
_sessions_lock = threading.Lock()


def _remember(chat_id, message_id, tracks):
    with _sessions_lock:
        _sessions[(chat_id, message_id)] = tracks
        while len(_sessions) > 500:
            _sessions.popitem(last=False)


def _recall(chat_id, message_id):
    with _sessions_lock:
        return _sessions.get((chat_id, message_id))


def results_page(tracks, page):
    pages = max(1, -(-len(tracks) // TRACKS_PER_PAGE))
    page = min(max(page, 1), pages)
    start = (page - 1) * TRACKS_PER_PAGE
    lines = []
    for i, t in enumerate(tracks[start:start + TRACKS_PER_PAGE], start + 1):
        lines.append(f"{i}. {html.escape(t['name'])}  <i>{format_duration(t['duration'])}</i>")
    if pages > 1:
        lines.append(f"\n{page}/{pages}")

    kb = types.InlineKeyboardMarkup()
    numbers = [
        types.InlineKeyboardButton(str(i), callback_data=f"dl:{i - 1}")
        for i in range(start + 1, min(start + TRACKS_PER_PAGE, len(tracks)) + 1)
    ]
    for row in range(0, len(numbers), 5):
        kb.row(*numbers[row:row + 5])
    nav = []
    if page > 1:
        nav.append(types.InlineKeyboardButton("« Prev", callback_data=f"pg:{page - 1}"))
    if page < pages:
        nav.append(types.InlineKeyboardButton("Next »", callback_data=f"pg:{page + 1}"))
    if nav:
        kb.row(*nav)
    return "\n".join(lines), kb


def send_search(chat_id, query, header=None):
    header = header or f"<b>{html.escape(query)}</b>\n\n"
    wait = bot.send_message(chat_id, f"Searching <b>{html.escape(query)}</b>…")
    try:
        tracks = search_soundcloud(query)
    except Exception:
        log.exception("search failed")
        bot.edit_message_text("❌ Search failed. Please try again later.", chat_id, wait.message_id)
        return
    if not tracks:
        bot.edit_message_text(f"Nothing found for <b>{html.escape(query)}</b>.", chat_id, wait.message_id)
        return
    text, kb = results_page(tracks, 1)
    bot.edit_message_text(header + text, chat_id, wait.message_id, reply_markup=kb, disable_web_page_preview=True)
    _remember(chat_id, wait.message_id, tracks)


def send_track(chat_id, track):
    cached_id = cache_get("tgfile2:" + track["url"], ttl=None)
    if cached_id:
        try:
            bot.send_audio(chat_id, cached_id, caption=audio_caption(track))
            return
        except Exception:
            log.info("cached file_id expired, downloading again")

    if track["duration"] > MAX_TRACK_SECONDS:
        bot.send_message(chat_id, "❌ This track is too long to send (max 20 minutes).")
        return

    status = bot.send_message(chat_id, f"Downloading <b>{html.escape(track['name'])}</b>…")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path, _ = download_track(track["url"], tmp)
            cover_path, thumb = fetch_cover(track.get("cover"), tmp)
            path = tag_mp3(path, track, cover_path)
            if os.path.getsize(path) > MAX_UPLOAD_BYTES:
                raise RuntimeError("File is larger than 50 MB")
            with open(path, "rb") as f:
                msg = bot.send_audio(
                    chat_id, f, title=track["title"], performer=track["artist"],
                    duration=track["duration"] or None, thumbnail=thumb,
                    caption=audio_caption(track),
                )
        if msg.audio:
            cache_set("tgfile2:" + track["url"], msg.audio.file_id)
        bot.delete_message(chat_id, status.message_id)
    except Exception as e:
        log.exception("download failed")
        bot.edit_message_text(f"❌ Could not download this track: {html.escape(str(e))}", chat_id, status.message_id)


def handle_identify(message, file_id, file_unique_id, file_size):
    chat_id = message.chat.id
    cached = cache_get("shazam:" + file_unique_id)
    if cached is None:
        if file_size and file_size > 20 * 1024 * 1024:
            bot.reply_to(message, "❌ File is too big (Telegram bots can download up to 20 MB).")
            return
        status = bot.reply_to(message, "🎧 Listening… identifying the track.")
        try:
            data = bot.download_file(bot.get_file(file_id).file_path)
            with tempfile.NamedTemporaryFile(suffix=".audio") as tmp:
                tmp.write(data)
                tmp.flush()
                result = identify(tmp.name)
        except Exception as e:
            log.exception("identify failed")
            bot.edit_message_text(f"❌ Could not process audio: {html.escape(str(e))}", chat_id, status.message_id)
            return
        bot.delete_message(chat_id, status.message_id)
        cached = result or {}
        cache_set("shazam:" + file_unique_id, cached)

    if not cached:
        bot.reply_to(message, "😕 Could not identify this track. Try a longer or clearer recording.")
        return
    header = f"<b>{html.escape(cached['artist'])} — {html.escape(cached['title'])}</b>\n\n"
    send_search(chat_id, f"{cached['artist']} {cached['title']}", header=header)


HELP_TEXT = (
    "🎵 <b>Music Bot</b>\n\n"
    "• Send a song name — I'll search SoundCloud\n"
    "• Send an audio file, voice message or video note — I'll identify the song\n\n"
    "<b>Commands</b>\n"
    "/search &lt;query&gt; — search SoundCloud\n"
    "/cache — cache status\n"
    "/help — this message"
)

if bot:

    @bot.message_handler(commands=["start", "help"])
    def cmd_help(message):
        bot.send_message(message.chat.id, HELP_TEXT)

    @bot.message_handler(commands=["search"])
    def cmd_search(message):
        query = message.text.partition(" ")[2].strip()
        if not query:
            bot.reply_to(message, "Usage: /search &lt;song name or artist&gt;")
            return
        send_search(message.chat.id, query)

    @bot.message_handler(commands=["cache"])
    def cmd_cache(message):
        bot.send_message(message.chat.id, f"📊 Cache entries: <b>{cache_size()}</b>")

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
            bot.reply_to(message, "Unknown command. Send /help")
            return
        send_search(message.chat.id, message.text.strip())

    @bot.callback_query_handler(func=lambda c: True)
    def on_callback(call):
        chat_id, message_id = call.message.chat.id, call.message.message_id
        tracks = _recall(chat_id, message_id)
        if tracks is None:
            bot.answer_callback_query(call.id, "⌛ These results expired. Search again.")
            return
        kind, _, value = call.data.partition(":")
        if kind == "pg":
            text, kb = results_page(tracks, int(value))
            bot.answer_callback_query(call.id)
            try:
                bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, disable_web_page_preview=True)
            except apihelper.ApiTelegramException as e:
                if "message is not modified" not in str(e):
                    raise
        elif kind == "dl":
            idx = int(value)
            if not 0 <= idx < len(tracks):
                bot.answer_callback_query(call.id, "❌ Unknown track")
                return
            bot.answer_callback_query(call.id, "Sending…")
            send_track(chat_id, tracks[idx])
        else:
            bot.answer_callback_query(call.id)


def run_bot():
    global bot_status
    while True:
        try:
            me = bot.get_me()
            bot_status = f"✅ Telegram bot **@{me.username}** is running."
            log.info("🚀 Bot @%s started (long polling)", me.username)
            bot.infinity_polling(timeout=30, long_polling_timeout=30, skip_pending=True)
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
    if bot:
        bot_status = "⏳ Connecting to Telegram…"
        threading.Thread(target=run_bot, daemon=True, name="telegram-bot").start()
    demo.launch()
