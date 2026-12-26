"""Shared vectors: the Python mirror (and the Rust binary when present)
must rank these exactly as rust_core/tests/vectors.txt prescribes."""

from pathlib import Path

from providers import core_bridge
from providers.ranking import order_tracks, pin_exact_match

VECTORS = Path(__file__).parent.parent / "rust_core" / "tests" / "vectors.txt"


def _cases():
    cases, query, tracks, expected = [], None, [], None
    for raw in VECTORS.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\n")
        if not line or line.startswith("#"):
            if query is not None and tracks:
                cases.append((query, tracks, expected))
            query, tracks, expected = None, [], None
            continue
        if line.startswith("QUERY\t"):
            query = line.split("\t", 1)[1]
        elif line.startswith("EXPECTED\t"):
            expected = [int(x) for x in line.split("\t", 1)[1].split(",") if x]
        else:
            _id, source, score, title, artist = line.split("|")
            tracks.append({"id": _id, "source": source, "music_score": float(score),
                           "title": title, "artist": artist})
    if query is not None and tracks:
        cases.append((query, tracks, expected))
    return cases


def test_vectors_present():
    assert len(_cases()) >= 5


def test_python_mirror_matches_vectors():
    for query, tracks, expected in _cases():
        ordered = order_tracks(query, [dict(t) for t in tracks])
        # ids are unique per case ("0".."n"), so id lookup is exact:
        got = [next(i for i, t in enumerate(tracks) if t["id"] == o["id"]) for o in ordered]
        assert got == expected, f"query={query!r}"


def test_pin_exact_match_legacy_semantics():
    def t(title, tid):
        return {"id": tid, "title": title, "artist": "Artist", "source": "youtube"}

    tracks = [t("Other A", "a"), t("Other B", "b"), t("Other C", "c"), t("Hello", "h")]
    pinned = pin_exact_match("hello", tracks)
    assert [x["id"] for x in pinned] == ["a", "b", "h", "c"]
    # Already inside top-3: nothing moves (first exact wins).
    tracks2 = [t("Other A", "a"), t("Hello", "h"), t("Other B", "b"), t("Other C", "c")]
    assert [x["id"] for x in pin_exact_match("hello", tracks2)] == ["a", "h", "b", "c"]


def test_core_bridge_matches_vectors():
    # Uses the Rust binary when one is resolvable, else the Python mirror;
    # either way the shared vectors must hold.
    for query, tracks, expected in _cases():
        assert core_bridge.rank_order(query, [dict(t) for t in tracks]) == expected, query
