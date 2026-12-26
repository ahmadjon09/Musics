"""Merged music search: SoundCloud + YouTube in parallel, ranked once.

Providers run concurrently with a shared deadline (SEARCH_WAIT_SECONDS);
the first provider to answer does not cut the other off early (legacy
behaviour worth keeping — a fast YouTube reply used to hide SoundCloud
results). Merged lists are ranked by the Rust core (Python mirror via
core_bridge) and cached per (query, limit, cookie/egress scope) so a
repeat query is one memory lookup.
"""

import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import config
from . import core_bridge
from . import soundcloud as sc_mod
from . import youtube as yt_mod
from .cache_mem import CACHE
from .textutil import strip_emojis
from .tracks import is_downloadable, normalize_track, soundcloud_cookie_scope
from . import ytdlp_client

log = logging.getLogger("kuyim.search")

SEARCH_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="search")


def _merged_key(query, limit):
    return (f"merged:{soundcloud_cookie_scope(sc_mod.SC_COOKIES)}:"
            f"{ytdlp_client.youtube_cookie_scope()}:{ytdlp_client.youtube_egress_scope()}:"
            f"{limit}:{query.lower()}")


def merge_results(soundcloud, youtube, limit):
    """Legacy interleave (SC, SC, YT) keeping provider order pre-ranking."""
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


def order_results(query, tracks):
    tracks = [normalize_track(dict(t)) for t in tracks]
    return core_bridge.rank_tracks(query, tracks)


def search_tracks(query, limit=config.SEARCH_LIMIT):
    query = strip_emojis(query)
    if not query or limit <= 0:
        return []
    key = _merged_key(query, limit)
    cached = CACHE.get(key, ttl=config.SEARCH_CACHE_TTL)
    if cached:
        available = [t for t in cached if is_downloadable(t, sc_mod.SC_COOKIES)]
        if available:
            return order_results(query, available)

    futures = {
        "soundcloud": SEARCH_POOL.submit(sc_mod.search, query, limit),
        "youtube": SEARCH_POOL.submit(yt_mod.search, query, limit),
    }
    providers = {future: name for name, future in futures.items()}
    pending = set(futures.values())
    results, successes = {}, 0
    deadline = time.monotonic() + config.SEARCH_WAIT_SECONDS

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
        remaining = max(0.0, deadline - time.monotonic())
        finished, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
        if not finished:
            break
        collect(finished)
    for future in pending:
        future.cancel()
        log.info("%s search timed out", providers[future])

    tracks = merge_results(results.get("soundcloud", []), results.get("youtube", []), limit)
    if not successes or (not tracks and successes < len(futures)):
        raise RuntimeError("Music search unavailable or incomplete")
    tracks = order_results(query, tracks)
    if tracks:
        CACHE.set(key, tracks, ttl=config.SEARCH_CACHE_TTL)
    return tracks


def related_tracks(track, limit=config.SEARCH_LIMIT):
    """Similar tracks: SoundCloud related list, else artist search (YouTube)."""
    if track.get("source") == "youtube":
        base = track.get("artist") or track.get("title") or ""
        return [t for t in search_tracks(str(base), limit + 1) if t["id"] != track.get("id")][:limit]
    return sc_mod.related(track, limit)
