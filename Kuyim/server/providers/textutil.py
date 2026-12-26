"""Text cleaning helpers — ported from legacy app.py (strip_emojis etc.).

External titles (SoundCloud/YouTube/Shazam) carry emoji, promotional
bracket notes and radio-edit cosmetics. These helpers produce the clean
display/metadata forms every provider shares. Musical version
descriptors inside parentheses (slowed, remix, live…) are KEPT as words:
they change which recording the user asked for.
"""

import re

_VERSION_DESCRIPTOR_RE = re.compile(
    r"(?i)\b(?:slowed|reverb|sped\s+up|speed\s+up|nightcore|remix|live|acoustic|"
    r"unplugged|cover|instrumental|karaoke|remaster(?:ed)?|extended|edit|mix|demo|"
    r"deluxe|mono|stereo|8d|bass\s+boosted)\b"
)


def strip_emojis(text):
    """Clean external text while retaining musical version descriptors."""
    text = "" if text is None else str(text)
    # Keep the keycap alternative first so its number/#/​* base is removed too.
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

    def clean_parenthetical(match):
        content = match.group(1).strip()
        return f" {content} " if content and _VERSION_DESCRIPTOR_RE.search(content) else ""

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


def format_duration(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


_FILENAME_UNSAFE = re.compile(r"[^\w\- ]+", re.UNICODE)


def safe_filename(name):
    cleaned = _FILENAME_UNSAFE.sub("", strip_emojis(name)).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned or "track")[:120]
