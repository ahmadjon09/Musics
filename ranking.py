"""Relevance ranking for music search results.

The providers return results in their own relevance order, which often puts
the track the user actually asked for below remixes, slowed/sped-up edits,
lyric videos and live versions. :func:`rank_results` re-sorts a merged result
list so that:

* an **exact** match of the query (title, or artist + title) always lands in
  the top-3 — usually first;
* tracks whose words all cover the query rank above partial matches;
* the **artist name** in the query matching the track's artist adds weight;
* *variant* words the user did NOT ask for (remix, slowed, sped up,
  nightcore, karaoke, cover, live, mashup, 8d, bass boosted …) push a track
  below plainer/original versions, while variants the user DID ask for are
  rewarded;
* noisy/long titles ("…(Official Video) [4K] (Lyrics)") are slightly
  penalised against a clean title with the same words;
* the providers' own official-release signal (``music_score``) breaks ties.

The sort is stable: equal scores keep the providers' original interleaved
order. Scoring is pure and cheap (string work only — no I/O), so it runs on
every search and every cache hit.
"""

import re

# Version descriptors that must not outrank the original when unrequested.
VARIANT_WORDS = (
    "remix", "rmx", "slowed", "reverb", "sped up", "speed up", "nightcore",
    "karaoke", "cover", "live", "mashup", "8d", "bass boosted", "acoustic",
    "instrumental", "extended", "radio edit", "edit", "demo", "unplugged",
    "remastered", "remaster", " slowed+reverb",
)

_VARIANT_RE = re.compile(
    r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(w.strip()) for w in sorted(VARIANT_WORDS, key=len, reverse=True)),
    re.I)

# Noise that makes a title look "dirty" next to a clean one.
_NOISE_RE = re.compile(
    r"(?i)\((?:official\s+)?(?:music\s+)?video\)|\[(?:4k|hd|lyrics?|official)\]|"
    r"\((?:lyrics?|official|visuali[sz]er)\)|\bofficial\s+(?:audio|video)\b")

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def normalize(text):
    """Lowercase, de-punctuate, collapse whitespace — comparable text."""
    text = "" if text is None else str(text)
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text):
    return set(_WORD_RE.findall(normalize(text)))


def variant_terms(text):
    """Variant descriptors present in `text` (lowercase)."""
    return {m.group(0).lower().strip() for m in _VARIANT_RE.finditer(normalize(text))}


def relevance_score(query, track):
    """Score of `track` for `query` (higher = better). Exact matches win big."""
    q_norm = normalize(query)
    q_tokens = tokens(q_norm)
    if not q_tokens:
        return 0.0

    title = normalize(track.get("title") or track.get("name"))
    artist = normalize(track.get("artist"))
    combined = f"{artist} {title}".strip()
    t_tokens = tokens(title)
    c_tokens = tokens(combined)
    a_tokens = tokens(artist)
    score = 0.0

    # --- exact / near-exact match -------------------------------------
    if q_norm == combined or q_norm == title:
        score += 100.0
    elif q_tokens == c_tokens:
        # same words, different order/extra separators ("song artist")
        score += 60.0

    # --- query word coverage ------------------------------------------
    common = q_tokens & c_tokens
    coverage = len(common) / len(q_tokens)
    score += 45.0 * coverage
    if coverage >= 1.0:
        score += 12.0  # every requested word is present

    # --- artist match ---------------------------------------------------
    if a_tokens:
        artist_overlap = len(q_tokens & a_tokens) / len(a_tokens)
        score += 18.0 * artist_overlap

    # --- title cleanliness ---------------------------------------------
    noise = len(_NOISE_RE.findall(track.get("title") or ""))
    score -= 3.0 * noise
    extra_words = len(c_tokens - q_tokens - a_tokens)
    score -= min(9.0, extra_words * 1.5)

    # --- version descriptors --------------------------------------------
    q_variants = variant_terms(q_norm)
    c_variants = variant_terms(combined)
    unrequested = c_variants - q_variants
    if unrequested:
        # remix/slowed/live… the user did not ask for → below the originals
        score -= 15.0 * min(3, len(unrequested))
    requested = c_variants & q_variants
    if requested:
        score += 10.0 * len(requested)

    # --- provider's official-release signal ------------------------------
    try:
        score += 2.0 * float(track.get("music_score") or 0)
    except (TypeError, ValueError):
        pass
    return score


def rank_results(query, tracks):
    """Stable sort of `tracks` by relevance to `query` (best first).

    Keeps the original order for equal scores, so the provider interleaving
    (SoundCloud ↔ YouTube) survives inside each relevance tier.
    """
    if not tracks:
        return tracks
    scored = [(relevance_score(query, track), index, track)
              for index, track in enumerate(tracks)]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [track for _, _, track in scored]


def is_exact_match(query, track):
    """True when `track` is an exact content match of `query` (the +100 case:
    query equals the title, the artist+title pair, or the same words)."""
    q_norm = normalize(query)
    if not q_norm:
        return False
    title = normalize(track.get("title") or track.get("name"))
    artist = normalize(track.get("artist"))
    combined = f"{artist} {title}".strip()
    if q_norm == combined or q_norm == title:
        return True
    q_toks, c_toks = tokens(q_norm), tokens(combined)
    return bool(q_toks) and q_toks == c_toks


def prefer_provider(tracks, preferred=("soundcloud",)):
    """Stable partition: results from `preferred` providers come first.

    When SoundCloud has any results they lead the list — the SoundCloud copy
    of the song the user asked for comes first — and YouTube fills in after
    them as the fallback. With no SoundCloud results the order is untouched.
    Order *inside* each provider group is preserved exactly as ranked.
    """
    if not tracks:
        return tracks
    preferred = {str(name).lower() for name in preferred}
    lead, rest = [], []
    for track in tracks:
        source = str((track or {}).get("source") or "").lower()
        (lead if source in preferred else rest).append(track)
    return lead + rest


def pin_exact_match(query, tracks, top=3):
    """Pull an exact query match back inside the top-`top` slots.

    ``prefer_provider`` may push an exact YouTube match below SoundCloud
    results; this keeps the "exact match in top-1..3" promise by moving the
    first exact match (when it sits below the cut) to the last top slot.
    Nothing moves when the list is short or an exact match is already there.
    """
    if len(tracks) <= top:
        return tracks
    for index, track in enumerate(tracks):
        if not is_exact_match(query, track):
            continue
        if index < top:
            return tracks  # already inside the top-3
        pinned = list(tracks)
        pinned.insert(top - 1, pinned.pop(index))
        return pinned
    return tracks
