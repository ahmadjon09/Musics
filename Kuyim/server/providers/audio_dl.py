"""Audio bytes pipeline: direct SoundCloud HLS -> yt-dlp fallback -> tag/fit.

Everything stays in RAM (Space disk is small; /dev/shm temp files only
where ffmpeg needs a seekable input). Size budget is a parameter
because the consumers differ: Telegram via tgcloud caps fetch responses
at 30 MB (bot asks for <=28 MB and we transcode down to fit), while a
direct client may accept the full 49 MB Telegram upload limit.
"""

import functools
import glob
import io
import logging
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import urljoin

import yt_dlp

from . import config
from . import core_bridge
from . import soundcloud as sc_mod
from . import ytdlp_client
from .tracks import pick_transcoding

log = logging.getLogger("kuyim.audio")

SEGMENT_POOL = ThreadPoolExecutor(max_workers=24, thread_name_prefix="segment")


class ProtectedTrackError(Exception):
    """No accessible full, unencrypted version of this track exists."""


@contextmanager
def ram_tempdir():
    """Temporary directory in RAM (/dev/shm) when available."""
    base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
    with tempfile.TemporaryDirectory(dir=base) as d:
        yield d


def with_retry(func, attempts=3, base_delay=0.5, log_ctx=""):
    delay = base_delay
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except Exception as e:
            if attempt >= attempts:
                raise
            log.info("%s failed (%s); retrying in %.1fs (%d/%d)",
                     log_ctx or getattr(func, "__name__", "call"), type(e).__name__, delay, attempt, attempts)
            time.sleep(delay)
            delay *= 2


def fetch_bytes(url, guest=False):
    session = sc_mod.sc_guest_http if guest else sc_mod.http
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return r.content


def _fetch_segment(url, guest=False):
    return with_retry(lambda: fetch_bytes(url, guest=guest), attempts=3, base_delay=0.5, log_ctx="segment")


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


def probe_duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, timeout=30)
        return float(out.stdout.decode().strip() or 0) or None
    except Exception:
        return None


def probe_bytes_duration(data):
    with ram_tempdir() as d:
        path = os.path.join(d, "probe")
        with open(path, "wb") as f:
            f.write(data)
        return probe_duration(path)


def check_not_truncated(actual_duration, expected_duration, approx_size, actual_size):
    if expected_duration and actual_duration and actual_duration < expected_duration * 0.9:
        raise RuntimeError(
            f"truncated: got {actual_duration:.0f}s of {expected_duration:.0f}s expected")
    if approx_size and actual_size and actual_size < approx_size * 0.8:
        raise RuntimeError(f"truncated: got {actual_size} bytes of ~{approx_size} expected")


def remux_to_m4a(data):
    """Fragmented MP4 (HLS AAC) -> normal M4A. Stream copy, no re-encoding."""
    with ram_tempdir() as d:
        src, out = os.path.join(d, "in.mp4"), os.path.join(d, "out.m4a")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-map", "0:a", "-c", "copy",
                        "-movflags", "+faststart", out], capture_output=True, check=True)
        with open(out, "rb") as f:
            return f.read()


def to_mp3(data, bitrate_kbps=192):
    """Extract the soundtrack of any audio/video bytes as MP3 (in RAM)."""
    with ram_tempdir() as d:
        src, dst = os.path.join(d, "input"), os.path.join(d, "audio.mp3")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2",
                        "-c:a", "libmp3lame", "-b:a", f"{bitrate_kbps}k", dst],
                       check=True, capture_output=True)
        with open(dst, "rb") as f:
            return f.read()


def download_direct(track):
    """SoundCloud API stream: parallel HLS segments joined in RAM."""
    tc = pick_transcoding(track.get("transcodings") or [])
    if not tc or track.get("policy") == "SNIP":
        raise ProtectedTrackError("No full stream")
    guest = track.get("auth_mode") == "guest"
    params = {"track_authorization": track["auth"]} if track.get("auth") else {}
    stream_url = sc_mod.api_get(tc["url"], _guest=guest, **params)["url"]
    lowered = stream_url.lower()
    if "/preview/" in lowered or re.search(r"/(?:preview|playlist)/0/30/", lowered):
        raise ProtectedTrackError("Only a preview is available")
    is_mp3 = "mpeg" in tc["mime"].lower() or tc["preset"].lower().startswith("mp3")
    if tc["protocol"].lower() in ("progressive", "http"):
        data = _fetch_segment(stream_url, guest=guest)
    else:
        session = sc_mod.sc_guest_http if guest else sc_mod.http
        response = session.get(stream_url, timeout=15)
        response.raise_for_status()
        init, segments = parse_m3u8(response.text, stream_url)
        if not segments:
            raise RuntimeError("Empty audio playlist")
        parts = list(SEGMENT_POOL.map(
            functools.partial(_fetch_segment, guest=guest),
            ([init] if init else []) + segments))
        if is_mp3:
            parts = [core_bridge.clean_mp3_segment(p) for p in parts]
        data = b"".join(parts)
    check_not_truncated(probe_bytes_duration(data), track.get("duration") or 0, 0, 0)
    if is_mp3:
        return data, "mp3"
    return remux_to_m4a(data), "m4a"


def _ytdlp_once(url, source, original_only, guest, max_bytes, attempt, out_dir):
    if original_only:
        audio_format = "download"
    elif source == "soundcloud":
        # yt-dlp labels previews in format_id; never silently send a 30s clip.
        audio_format = ('bestaudio[ext=mp3][format_id!*="preview"]/'
                        'bestaudio[ext=m4a][format_id!*="preview"]/'
                        'bestaudio[format_id!*="preview"]')
    else:
        audio_format = "bestaudio[ext=m4a]/bestaudio/best"
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": audio_format,
        "outtmpl": os.path.join(out_dir, "audio.%(ext)s"),
        "max_filesize": max_bytes,
        "socket_timeout": 30, "retries": 3, "fragment_retries": 10,
        "match_filter": yt_dlp.utils.match_filter_func(
            f"!is_live & duration <=? {config.MAX_TRACK_SECONDS}"),
    }
    if source == "youtube":
        opts.update({"concurrent_fragment_downloads": 8,
                     "http_chunk_size": 4 * 1024 * 1024,
                     "hls_prefer_native": True})
    with ytdlp_client.open_ydl(url, opts, attempt,
                               sc_cookies=sc_mod.SC_COOKIES if not guest else None) as ydl:
        info = ydl.extract_info(url, download=True) or {}
    files = sorted(f for f in glob.glob(os.path.join(out_dir, "audio.*"))
                   if not f.endswith((".part", ".ytdl", ".json", ".temp")))
    if not files:
        size = info.get("filesize") or info.get("filesize_approx") or 0
        if size > max_bytes:
            raise RuntimeError("File is larger than the size budget")
        raise RuntimeError("Download failed")
    path = files[0]
    size = os.path.getsize(path)
    if size > max_bytes:
        raise RuntimeError("File is larger than the size budget")
    expected_dur = info.get("duration") or 0
    approx_size = info.get("filesize") or info.get("filesize_approx") or 0
    actual_dur = probe_duration(path) if (expected_dur or approx_size) else None
    check_not_truncated(actual_dur, expected_dur, approx_size, size)
    ext = path.rsplit(".", 1)[-1].lower()
    with open(path, "rb") as f:
        data = f.read()
    return data, ext, info


def download_ytdlp(url, source="youtube", original_only=False, guest=False, max_bytes=None):
    max_bytes = max_bytes or config.MAX_UPLOAD_BYTES
    last_error = None
    for _attempt_no in range(2):  # one full retry for transient failures
        with ram_tempdir() as d:
            try:
                data, ext, _info = ytdlp_client.run_with_attempts(
                    url,
                    lambda attempt: _ytdlp_once(url, source, original_only, guest, max_bytes, attempt, d),
                    sc_cookies=None if guest else sc_mod.SC_COOKIES)
            except Exception as e:
                reason = ytdlp_client.classify_error(e)
                if reason in ("drm", "region") or "larger than" in str(e) or "Only a preview" in str(e):
                    raise
                last_error = e
                continue
            if ext not in ("mp3", "m4a"):
                data, ext = to_mp3(data), "mp3"
            return data, ext
    raise last_error


def download_audio(track, max_bytes=None):
    """(bytes, ext) for a full track: direct SoundCloud first, yt-dlp fallback."""
    max_bytes = max_bytes or config.MAX_UPLOAD_BYTES
    source = track.get("source", "soundcloud")
    original_only = source == "soundcloud" and track.get("policy") == "SNIP"
    if original_only and not track.get("has_original"):
        raise ProtectedTrackError("Only a preview is available")
    tc = pick_transcoding(track.get("transcodings") or []) if source == "soundcloud" else None
    if tc and not (tc["preset"].lower().startswith("opus") or "opus" in tc["mime"].lower()) and not original_only:
        try:
            data, ext = download_direct(track)
            if len(data) <= max_bytes:
                return data, ext
            log.info("direct audio %d bytes exceeds budget %d; refetching via yt-dlp cap", len(data), max_bytes)
        except ProtectedTrackError:
            raise
        except Exception as e:
            log.info("direct download unavailable (%s), trying yt-dlp", type(e).__name__)
    try:
        return download_ytdlp(track["url"], source=source, original_only=original_only,
                              guest=track.get("auth_mode") == "guest", max_bytes=max_bytes)
    except Exception as e:
        reason = ytdlp_client.classify_error(e)
        if isinstance(e, yt_dlp.utils.DownloadError) and reason in ("drm", "region", "unavailable"):
            raise ProtectedTrackError(str(e)) from e
        raise


def extract_audio_from_url(url, max_bytes=None):
    """Audio (mp3) bytes from any yt-dlp-supported URL — the bot's link flow."""
    max_bytes = max_bytes or config.BOT_MAX_BYTES
    source = "soundcloud" if ytdlp_client.is_soundcloud_url(url) else "youtube"
    return download_ytdlp(url, source=source, max_bytes=max_bytes)


def fetch_cover(url):
    """Album art in memory: (jpeg_500_bytes, telegram_thumb_bytes) or (None, None)."""
    if not url:
        return None, None
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(fetch_bytes(url))).convert("RGB")
    except Exception as e:
        log.warning("cover download failed: %s", e)
        return None, None
    cover = io.BytesIO()
    img.resize((500, 500)).save(cover, "JPEG", quality=90)
    thumb = io.BytesIO()
    img.resize((320, 320)).save(thumb, "JPEG", quality=85)
    return cover.getvalue(), thumb.getvalue()


def tag_audio(data, ext, track, cover):
    """Write title/artist and embed album art — in memory with mutagen."""
    from mutagen.id3 import APIC, ID3, TIT2, TPE1, ID3NoHeaderError
    from mutagen.mp4 import MP4, MP4Cover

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


def transcode_to_fit(data, ext, track, max_bytes):
    """Re-encode at the planned bitrate until the file fits max_bytes.

    The tgcloud bot lacks a byte channel larger than its 30 MB fetch cap,
    so an over-budget track is transcoded (AAC/M4A, <=320 kbps ladder from
    the Rust core planner) instead of failing outright.
    """
    if len(data) <= max_bytes:
        return data, ext
    duration = track.get("duration") or probe_bytes_duration(data) or 0
    bitrate = core_bridge.plan_bitrate(duration, max_bytes)
    for _ in range(2):
        with ram_tempdir() as d:
            src, dst = os.path.join(d, "in"), os.path.join(d, "out.m4a")
            with open(src, "wb") as f:
                f.write(data)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2",
                            "-c:a", "aac", "-b:a", f"{bitrate}k", "-movflags", "+faststart", dst],
                           capture_output=True, check=True)
            with open(dst, "rb") as f:
                fitted = f.read()
        if len(fitted) <= max_bytes:
            return fitted, "m4a"
        data = fitted
        bitrate = max(48, bitrate // 2)
    raise RuntimeError("Could not fit audio into the size budget")


def prepare_audio(track, max_bytes=None, with_cover=True):
    """Full pipeline: download -> fit to budget -> tag. Returns (bytes, ext, name)."""
    from .textutil import safe_filename

    max_bytes = max_bytes or config.BOT_MAX_BYTES
    data, ext = download_audio(track, max_bytes=max_bytes)
    data, ext = transcode_to_fit(data, ext, track, max_bytes)
    cover = None
    if with_cover:
        cover, _thumb = fetch_cover(track.get("cover"))
    data = tag_audio(data, ext, track, cover)
    if len(data) > max_bytes:  # tags pushed it over; drop cover bytes by refit
        data, ext = transcode_to_fit(data, ext, track, max_bytes)
    name = safe_filename(f"{track.get('artist') or ''} - {track.get('title') or ''}") + "." + ext
    return data, ext, name
