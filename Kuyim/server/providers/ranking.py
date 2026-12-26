"""Relevance ranking — Python mirror of rust_core/src/main.rs `rank`.

The Rust binary is the primary path (see core_bridge.py); this module is
the exact same algorithm in Python so the Space keeps working when no
binary is present. Both are tested against rust_core/tests/vectors.txt.

Weights are the legacy ranking.py weights, preserved deliberately:
exact match +100, token-set equality +60, coverage 45 (+12 full),
artist overlap 18, noise -3 each, extra-word penalty to -9,
unrequested variants -15 (max 3), requested variants +10,
2 * provider music_score, SoundCloud bonus +20, exact match pinned
into the top-3.
"""

import re

VARIANT_WORDS = (
    "remix", "rmx", "slowed", "reverb", "sped up", "speed up", "nightcore",
    "karaoke", "cover", "live", "mashup", "8d", "bass boosted", "acoustic",
    "instrumental", "extended", "radio edit", "edit", "demo", "unplugged",
    "remastered", "remaster",
)

_PAREN_NOISE = {
    "video", "official video", "music video", "official music video",
    "lyric", "lyrics", "official", "visualizer", "visualiser",
}
_BRACKET_NOISE = {"4k", "hd", "lyric", "lyrics", "official"}


def normalize(text):
    """Lowercase, de-punctuate, collapse whitespace (mirrors Rust)."""
    text = "" if text is None else str(text)
    chars = []
    last_was_space = True
    for ch in text.lower():
        if ch.isalnum():
            chars.append(ch)
            last_was_space = False
        elif not last_was_space:
            chars.append(" ")
            last_was_space = True
    return "".join(chars).strip()


def tokens(text):
    return set(normalize(text).split())


def variant_terms(normalized):
    found = set()
    for variant in VARIANT_WORDS:
        start = 0
        while True:
            idx = normalized.find(variant, start)
            if idx < 0:
                break
            before_ok = idx == 0 or not (normalized[idx - 1].isalnum() or normalized[idx - 1] == "_")
            end = idx + len(variant)
            after_ok = end == len(normalized) or not (normalized[end].isalnum() or normalized[end] == "_")
            if before_ok and after_ok:
                found.add(variant)
            start = idx + 1
    return found


def noise_count(raw_title):
    """Bracket/phrase noise count (mirrors Rust noise_count incl. masking)."""
    lower = (raw_title or "").lower()
    chars = list(lower)
    masked = list(chars)
    count = 0
    i = 0
    while i < len(chars):
        ch = chars[i]
        if ch in "([":
            close = ")" if ch == "(" else "]"
            j = i + 1
            while j < len(chars) and chars[j] != close:
                j += 1
            if j < len(chars):
                inner = " ".join("".join(chars[i + 1:j]).split())
                hit = inner in (_PAREN_NOISE if ch == "(" else _BRACKET_NOISE)
                if hit:
                    count += 1
                for k in range(i, j + 1):
                    masked[k] = " "
                i = j
        i += 1
    words = re.findall(r"[^\W_]+", "".join(masked), flags=re.UNICODE)
    for a, b in zip(words, words[1:]):
        if a == "official" and b in ("audio", "video"):
            count += 1
    return count


def _combined(title_norm, artist_norm):
    if title_norm and artist_norm:
        return f"{artist_norm} {title_norm}"
    return title_norm or artist_norm


def relevance_score(query, track):
    """Score of `track` for `query` (higher = better)."""
    q_norm = normalize(query)
    q_tokens = set(q_norm.split())
    if not q_tokens:
        return 0.0
    title_raw = track.get("title") or track.get("name") or ""
    title = normalize(title_raw)
    artist = normalize(track.get("artist"))
    combined = _combined(title, artist)
    c_tokens = set(combined.split())
    a_tokens = tokens(track.get("artist"))

    score = 0.0
    if q_norm == combined or q_norm == title:
        score += 100.0
    elif q_tokens == c_tokens:
        score += 60.0

    coverage = len(q_tokens & c_tokens) / len(q_tokens)
    score += 45.0 * coverage
    if coverage >= 1.0:
        score += 12.0

    if a_tokens:
        score += 18.0 * (len(q_tokens & a_tokens) / len(a_tokens))

    score -= 3.0 * noise_count(title_raw)
    extra = c_tokens - q_tokens - a_tokens
    score -= min(9.0, len(extra) * 1.5)

    q_variants = variant_terms(q_norm)
    c_variants = variant_terms(combined)
    unrequested = c_variants - q_variants
    if unrequested:
        score -= 15.0 * min(3, len(unrequested))
    requested = c_variants & q_variants
    if requested:
        score += 10.0 * len(requested)

    try:
        score += 2.0 * float(track.get("music_score") or 0)
    except (TypeError, ValueError):
        pass
    return score


def is_exact_match(query, track):
    q_norm = normalize(query)
    if not q_norm:
        return False
    title = normalize(track.get("title") or track.get("name"))
    artist = normalize(track.get("artist"))
    combined = _combined(title, artist)
    if q_norm == combined or q_norm == title:
        return True
    q_toks, c_toks = set(q_norm.split()), set(combined.split())
    return bool(q_toks) and q_toks == c_toks


def rank_results(query, tracks, provider_bonus=None):
    """Stable sort by relevance (best first); provider_bonus(track)->float."""
    if not tracks:
        return tracks

    def total(item):
        index, track = item
        bonus = provider_bonus(track) if provider_bonus else 0.0
        return (-(relevance_score(query, track) + bonus), index)

    return [track for _, track in sorted(enumerate(tracks), key=total)]


def soundcloud_bonus(track):
    return 20.0 if track.get("source") == "soundcloud" else 0.0


def pin_exact_match(query, tracks, top=3):
    if len(tracks) <= top:
        return tracks
    for index, track in enumerate(tracks):
        if not is_exact_match(query, track):
            continue
        if index < top:
            return tracks
        pinned = list(tracks)
        pinned.insert(top - 1, pinned.pop(index))
        return pinned
    return tracks


def order_tracks(query, tracks):
    """Full legacy ordering: relevance + SoundCloud bonus + exact pin."""
    return pin_exact_match(query, rank_results(query, tracks, provider_bonus=soundcloud_bonus))
