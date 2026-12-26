"""Song recognition: decode (ffmpeg pipe) -> enhance (Rust) -> Shazam -> search.

The tgcloud bot cannot run ffmpeg (V8 isolate: no fs, no WASM, no child
processes), so it forwards the user's audio/video/voice file bytes here;
this module extracts the mono 16 kHz stream with ffmpeg, keeps the
loudest 12 s window (Rust core), sends WAV to ShazamIO, then walks the
legacy fallback query chain (artist+title, title, ISRC via MusicBrainz,
artist alone) until a downloadable candidate list is found.
"""

import asyncio
import logging
import subprocess
import threading

import requests

from . import config
from . import core_bridge
from . import search as search_mod
from .audio_dl import with_retry
from .textutil import strip_emojis

log = logging.getLogger("kuyim.recognize")

_MUSICBRAINZ_HEADERS = {
    "User-Agent": "Kuyim audio engine (https://github.com/ahmadjon09/Musics)",
}
_mb_http = requests.Session()
_mb_http.headers.update(_MUSICBRAINZ_HEADERS)


def decode_audio_file(path):
    """Any audio/video file -> mono 16 kHz f32 samples (ffmpeg pipe)."""
    return decode_audio_bytes(_read_file(path))


def decode_audio_bytes(data):
    """Media bytes in RAM -> mono 16 kHz f32 samples via ffmpeg stdin pipe.

    ffmpeg sniffs the container (mp3/m4a/ogg/wav/mp4/webm…) from the
    stream headers on pipe:0, so no temp file is needed at all.
    """
    import array

    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0",
         "-t", str(config.MAX_INPUT_SECONDS),
         "-vn", "-ac", "1", "-ar", str(config.SAMPLE_RATE), "-f", "f32le", "pipe:1"],
        input=data, capture_output=True, check=True)
    arr = array.array("f")
    arr.frombytes(proc.stdout[:len(proc.stdout) - len(proc.stdout) % 4])
    return list(arr)


def _read_file(path):
    with open(path, "rb") as f:
        return f.read()


class _AsyncRunner:
    """One shared asyncio loop (fresh loops leak fds — legacy lesson)."""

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


_ASYNC = _AsyncRunner()


async def _shazam(wav):
    from shazamio import Shazam
    async with Shazam() as shazam:
        return await shazam.recognize(wav)


def _shazam_recognize(wav):
    return with_retry(lambda: _ASYNC.run(_shazam(wav), timeout=90),
                      attempts=2, base_delay=1.0, log_ctx="shazam recognize")


def isrc_lookup(isrc):
    """Resolve an ISRC to (artist, title) via MusicBrainz (no key)."""
    if not isrc:
        return None
    try:
        r = _mb_http.get("https://musicbrainz.org/ws/2/recording/",
                         params={"query": f"isrc:{isrc}", "fmt": "json", "limit": 3},
                         timeout=(8, 15))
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
    """Ordered fallback search queries from Shazam metadata."""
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
        queries.append(artist)
    seen = set()
    return [q for q in queries if q and not (q.lower() in seen or seen.add(q.lower()))]


def search_by_recognition(result, partial_search=None, limit=15):
    """First query in the chain that yields downloadable tracks wins."""
    search_fn = partial_search or search_mod.search_tracks
    for query in recognition_queries(result):
        try:
            tracks = search_fn(query, limit=limit)
        except TypeError:
            tracks = search_fn(query, limit)
        except Exception as e:
            log.info("recognition search %r failed (%s)", query, type(e).__name__)
            continue
        if tracks:
            return query, tracks
    return None, []


def identify_samples(samples, enhance_fn=None):
    """Enhanced-ready samples -> recognized dict or None (shared by API + UI)."""
    if len(samples) < config.SAMPLE_RATE * 2:
        raise ValueError("Audio is too short (need at least 2 seconds).")
    if enhance_fn is not None:
        samples = enhance_fn(samples)
    else:
        samples = core_bridge.enhance_samples(samples, config.SAMPLE_RATE,
                                              config.RECOGNITION_WINDOW_SECONDS)
    result = _shazam_recognize(
        core_bridge.samples_to_wav(samples, config.SAMPLE_RATE))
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


def identify_bytes(data, use_enhance_core=True):
    """Media bytes -> recognized dict or None."""
    samples = decode_audio_bytes(data)
    return identify_samples(samples, enhance_fn=None if use_enhance_core else (lambda s: s))


def identify_file(path, use_enhance_core=True):
    return identify_bytes(_read_file(path), use_enhance_core=use_enhance_core)


def recognize_media(data, limit=15):
    """Full bot flow: identify, then find downloadable candidates.

    Returns {"recognized": {...}|None, "query": str|None, "tracks": [...]}.
    """
    recognized = identify_bytes(data)
    if not recognized:
        return {"recognized": None, "query": None, "tracks": []}
    query, tracks = search_by_recognition(recognized, limit=limit)
    return {"recognized": recognized, "query": query, "tracks": tracks}
