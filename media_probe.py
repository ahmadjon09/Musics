"""Fast media probing: kind / dimensions / duration from file HEADERS only.

The bot used to classify every downloaded file by extension and, when it
needed real dimensions or a duration, spawned ffprobe (or decoded the whole
image with PIL). This module parses just the container headers — PNG IHDR,
JPEG SOF, GIF logical screen + frame count, WebP canvas, MP4/MOV boxes
(mvhd/tkhd/hdlr/stsz) and MP3 frame headers — which is microseconds of work
and zero decoding.

On the Space there is usually no Rust toolchain, so the same parser also
ships as a tiny std-only Rust binary (`rust_core/`, built by the
``build-media-probe`` GitHub workflow and published as a rolling release
asset). `ensure_rust_binary` downloads it once into the HF Bucket mount
(`/data/bin/`) and every probe after that is a single-digit-ms subprocess.
Whenever the binary is missing or fails, the pure-Python parser below does
exactly the same job — probing is only an optimisation, never a requirement.
"""

import json
import logging
import os
import shutil
import subprocess
import threading

log = logging.getLogger("musics.media_probe")

RELEASE_URL = ("https://github.com/ahmadjon09/Musics/releases/download/"
               "media-probe-latest/media-probe-linux-x86_64")
_BIN_NAME = "media-probe"
_REPO_DIR = os.path.dirname(os.path.abspath(__file__))
_download_lock = threading.Lock()
_download_tried = False
_rust_ok = None  # None=unknown, True/False after the first real check


# --------------------------------------------------------------------------
# binary location / download
# --------------------------------------------------------------------------

def _bin_candidates():
    env = os.getenv("MEDIA_PROBE_BIN", "").strip()
    candidates = [env] if env else []
    candidates.append("/data/bin/" + _BIN_NAME)
    candidates.append(os.path.join(_REPO_DIR, "bin", _BIN_NAME))
    candidates.append(os.path.join(_REPO_DIR, "rust_core", "target", "release", _BIN_NAME))
    return candidates


def rust_binary_path():
    """Path of a usable Rust probe binary, or None (Python fallback then)."""
    for path in _bin_candidates():
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _download_dir():
    if os.path.isdir("/data"):
        return "/data/bin"
    return os.path.join(_REPO_DIR, "bin")


def ensure_rust_binary():
    """Download the Rust probe binary once (background-safe, idempotent).

    Returns the binary path or None. Failures are logged once and the bot
    simply keeps using the Python parser — this must never break startup.
    """
    global _download_tried, _rust_ok
    found = rust_binary_path()
    if found:
        _rust_ok = True
        return found
    with _download_lock:
        if _download_tried:
            return rust_binary_path()
        _download_tried = True
    try:
        import urllib.request
        dest_dir = _download_dir()
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, _BIN_NAME)
        tmp = dest + ".tmp"
        req = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "MusicsBot/media-probe"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(tmp, "wb") as f:
            shutil.copyfileobj(resp, f, length=1024 * 256)
        size = os.path.getsize(tmp)
        if not (20_000 < size < 20 * 1024 * 1024):  # sanity: a real static binary
            os.unlink(tmp)
            log.info("media-probe download rejected (size=%d); using Python fallback", size)
            _rust_ok = False
            return None
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
        # Smoke-test it before trusting it.
        out = subprocess.run([dest, "--version"], capture_output=True, timeout=10)
        if out.returncode != 0:
            log.info("media-probe binary failed its --version check; using Python fallback")
            _rust_ok = False
            return None
        log.info("media-probe (Rust) ready at %s (%d bytes)", dest, size)
        _rust_ok = True
        return dest
    except Exception as e:
        log.info("media-probe download unavailable (%s); using Python fallback", type(e).__name__)
        _rust_ok = False
        return None


def start_rust_download():
    """Kick off `ensure_rust_binary` on a daemon thread (call at startup)."""
    threading.Thread(target=ensure_rust_binary, name="media-probe-download", daemon=True).start()


# --------------------------------------------------------------------------
# pure-Python header parsers (the fallback — mirrors rust_core/src/main.rs)
# --------------------------------------------------------------------------

def _empty():
    return {"kind": None, "width": None, "height": None, "duration": None,
            "frames": None, "animated": False, "bitrate": None}


def _probe_png(data):
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    info = _empty()
    info.update(kind="photo", width=int.from_bytes(data[16:20], "big"),
                height=int.from_bytes(data[20:24], "big"))
    return info


def _probe_jpeg(data):
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seglen = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2) and i + 9 <= n:  # SOF0/1/2
            info = _empty()
            info.update(kind="photo", width=int.from_bytes(data[i + 7:i + 9], "big"),
                        height=int.from_bytes(data[i + 5:i + 7], "big"))
            return info
        if seglen < 2:
            return None
        i += 2 + seglen
    return None


def _gif_blocks(data, start, frames):
    """Walk GIF blocks from `start`; return (frame_count, end_index)."""
    i, n = start, len(data)
    while i < n:
        block = data[i]
        if block == 0x3B:  # trailer
            return frames, i + 1
        if block == 0x21:  # extension: label + sub-blocks
            i += 2
        elif block == 0x2C:  # image descriptor
            if i + 10 > n:
                return frames, n
            packed = data[i + 9]
            frames += 1
            i += 10
            if packed & 0x80:  # local color table
                i += 3 * (2 ** ((packed & 0x07) + 1))
            if i < n:
                i += 1  # LZW minimum code size
        else:
            return frames, i
        # skip sub-blocks: repeated (size byte + that many bytes), 0 ends
        while i < n:
            size = data[i]
            i += 1 + size
            if size == 0:
                break
    return frames, n


def _probe_gif(data):
    if len(data) < 13:
        return None
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    packed = data[10]
    start = 13
    if packed & 0x80:  # global color table
        start += 3 * (2 ** ((packed & 0x07) + 1))
    frames, _ = _gif_blocks(data, start, 0)
    info = _empty()
    info.update(kind="animation", width=width, height=height,
                frames=frames, animated=frames > 1)
    return info


def _probe_webp(data):
    if len(data) < 21 or data[12:16] not in (b"VP8X", b"VP8 ", b"VP8L"):
        return None
    info = _empty()
    info["kind"] = "photo"
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        info["width"] = int.from_bytes(data[24:27], "little") + 1
        info["height"] = int.from_bytes(data[27:30], "little") + 1
    elif chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        info["width"] = (bits & 0x3FFF) + 1
        info["height"] = ((bits >> 14) & 0x3FFF) + 1
    elif chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        info["width"] = int.from_bytes(data[26:28], "little") & 0x3FFF
        info["height"] = int.from_bytes(data[28:30], "little") & 0x3FFF
    return info


def _boxes(data, start, end):
    """Yield (type, content_start, content_end) for boxes in data[start:end]."""
    i = start
    while i + 8 <= end:
        size = int.from_bytes(data[i:i + 4], "big")
        typ = data[i + 4:i + 8]
        header = 8
        if size == 1:  # 64-bit largesize
            if i + 16 > end:
                return
            size = int.from_bytes(data[i + 8:i + 16], "big")
            header = 16
        elif size == 0:  # extends to EOF / parent end
            size = end - i
        if size < header:
            return
        yield typ, i + header, min(i + size, end)
        i += size


def _mvhd_duration(data, start, end):
    try:
        version = data[start]
        if version == 1:
            timescale = int.from_bytes(data[start + 20:start + 24], "big")
            duration = int.from_bytes(data[start + 24:start + 32], "big")
        else:
            timescale = int.from_bytes(data[start + 12:start + 16], "big")
            duration = int.from_bytes(data[start + 16:start + 20], "big")
        return duration / timescale if timescale else None
    except Exception:
        return None


def _tkhd_size(data, start, end):
    try:  # width/height are the last 8 bytes (16.16 fixed point each)
        width = int.from_bytes(data[end - 8:end - 4], "big") >> 16
        height = int.from_bytes(data[end - 4:end], "big") >> 16
        return width or None, height or None
    except Exception:
        return None, None


def _probe_mp4(data):
    if len(data) < 8 or data[4:8] != b"ftyp":
        return None
    info = _empty()
    info["kind"] = "video"
    for typ, start, end in _boxes(data, 0, len(data)):
        if typ != b"moov":
            continue
        for ttyp, tstart, tend in _boxes(data, start, end):
            if ttyp == b"mvhd":
                info["duration"] = _mvhd_duration(data, tstart, tend)
            elif ttyp == b"trak":
                handler, frames = None, None
                for ktyp, kstart, kend in _boxes(data, tstart, tend):
                    if ktyp == b"tkhd":
                        w, h = _tkhd_size(data, kstart, kend)
                        if w and not info["width"]:
                            info["width"], info["height"] = w, h
                    elif ktyp == b"mdia":
                        for mtyp, mstart, mend in _boxes(data, kstart, kend):
                            if mtyp == b"hdlr" and mstart + 12 <= mend:
                                handler = data[mstart + 8:mstart + 12]
                            elif mtyp == b"minf":
                                for ityp, istart, iend in _boxes(data, mstart, mend):
                                    if ityp == b"stbl":
                                        for styp, sstart, send in _boxes(data, istart, iend):
                                            if styp == b"stsz" and sstart + 12 <= send:
                                                frames = int.from_bytes(
                                                    data[sstart + 8:sstart + 12], "big")
                if handler == b"vide":
                    if frames:
                        info["frames"] = frames
                elif handler == b"soun":
                    info["kind"] = "audio" if not info["frames"] else info["kind"]
        break
    return info


_MP3_BITRATES = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
_MP3_RATES = [44100, 48000, 32000, None]


def _probe_mp3(data):
    i = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        size = 0
        for byte in data[6:10]:  # syncsafe integer
            size = (size << 7) | (byte & 0x7F)
        i = 10 + size
    n = len(data)
    while i + 4 <= n:
        if data[i] == 0xFF and data[i + 1] & 0xE0 == 0xE0:
            header = int.from_bytes(data[i:i + 4], "big")
            bitrate_idx = (header >> 12) & 0xF
            rate_idx = (header >> 10) & 0x3
            version = (header >> 19) & 0x3
            if version == 3 and bitrate_idx not in (0, 15) and _MP3_RATES[rate_idx]:
                info = _empty()
                info["kind"] = "audio"
                info["bitrate"] = _MP3_BITRATES[bitrate_idx] * 1000
                # CBR estimate over the audio payload (good enough for caps
                # and progress display; VBR files land close).
                payload = n - i
                info["duration"] = payload * 8 / info["bitrate"] if info["bitrate"] else None
                return info
            return None
        i += 1
    return None


def probe_bytes(data):
    """Parse media headers from raw bytes. Returns the info dict (kind may
    be None when the format is unknown — e.g. WebM/Matroska or raw streams)."""
    if not data:
        return _empty()
    head = data[:16]
    parsers = []
    if head.startswith(b"\x89PNG"):
        parsers = [_probe_png]
    elif head.startswith(b"\xff\xd8"):
        parsers = [_probe_jpeg]
    elif head.startswith((b"GIF87a", b"GIF89a")):
        parsers = [_probe_gif]
    elif head.startswith(b"RIFF") and data[8:12] == b"WEBP":
        parsers = [_probe_webp]
    elif len(data) >= 8 and data[4:8] == b"ftyp":
        parsers = [_probe_mp4]
    elif head.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        parsers = [_probe_mp3]
    elif head.startswith(b"\x1a\x45\xdf\xa3"):  # WebM/Matroska EBML
        info = _empty()
        info["kind"] = "video"
        return info
    for parse in parsers:
        try:
            result = parse(data)
        except Exception:
            result = None
        if result:
            return result
    return _empty()


def sniff_kind(data):
    """True media kind from magic bytes ('photo'/'video'/'animation'/'audio')
    or None when unknown. Corrects extension-based guesses (a GIF saved as
    .mp4, an MP4 stored under a .jpg name, …)."""
    return probe_bytes(data)["kind"]


# --------------------------------------------------------------------------
# file probing: Rust binary first, Python headers second, ffprobe last
# --------------------------------------------------------------------------

def _probe_rust(path):
    binary = rust_binary_path()
    if not binary:
        return None
    try:
        out = subprocess.run([binary, "probe", path], capture_output=True,
                             timeout=15, check=True)
        info = json.loads(out.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
        merged = _empty()
        merged.update(info)
        return merged
    except Exception as e:
        log.info("Rust media-probe failed (%s); Python fallback", type(e).__name__)
        return None


def _probe_ffprobe(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries",
             "stream=codec_type,width,height,nb_frames,r_frame_rate,bit_rate:format=duration",
             "-of", "json", path], capture_output=True, timeout=15, check=True)
        parsed = json.loads(out.stdout)
    except Exception:
        return None
    info = _empty()
    for stream in parsed.get("streams") or []:
        stype = stream.get("codec_type")
        if stype == "video" and info["kind"] != "video":
            info["kind"] = "animation" if (stream.get("nb_frames") or 0) and \
                str(path).lower().endswith(".gif") else "video"
            info["width"] = stream.get("width") or info["width"]
            info["height"] = stream.get("height") or info["height"]
            info["frames"] = stream.get("nb_frames") or info["frames"]
            if stream.get("bit_rate"):
                info["bitrate"] = int(stream["bit_rate"])
        elif stype == "audio":
            if info["kind"] is None:
                info["kind"] = "audio"
            if stream.get("bit_rate"):
                info["bitrate"] = int(stream["bit_rate"])
    fmt = parsed.get("format") or {}
    if fmt.get("duration"):
        info["duration"] = float(fmt["duration"])
    return info


def probe_file(path):
    """Full info dict for a file on disk: {"kind","width","height",
    "duration","frames","animated","bitrate"} (values may be None)."""
    info = _probe_rust(path)
    if info is not None and info["kind"] and (info["width"] or info["duration"]):
        return info
    try:
        with open(path, "rb") as f:
            head_info = probe_bytes(f.read())
    except OSError:
        head_info = _empty()
    merged = {**head_info, **{k: v for k, v in (info or {}).items() if v not in (None, False)}}
    if not merged["kind"] or ((not merged["width"] or not merged["duration"])
                              and str(path).lower().endswith((".webm", ".mkv", ".mp4", ".mov", ".m4v"))):
        ff = _probe_ffprobe(path)
        if ff:
            for key, value in ff.items():
                if merged.get(key) in (None, False) and value not in (None, False):
                    merged[key] = value
    merged["animated"] = bool(merged.get("animated") or
                              (merged.get("frames") or 0) > 1 and merged["kind"] == "animation")
    return merged
