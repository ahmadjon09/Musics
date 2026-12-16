"""Relevance ranking tests (ranking.py + search_tracks integration).

The user-facing promise: the track they asked for is in the top-3 (usually
first), and unrequested remix/slowed/live edits sit below plain originals.
"""
import unittest

from ranking import (normalize, tokens, variant_terms, relevance_score, rank_results,
                     is_exact_match, pin_exact_match)


def track(title, artist="Artist", **extra):
    data = {"id": title, "title": title, "artist": artist, "duration": 200,
            "url": "u://" + title, "source": "soundcloud"}
    data.update(extra)
    return data


class NormalizeTests(unittest.TestCase):
    def test_normalize_lowercases_and_strips_punctuation(self):
        self.assertEqual(normalize("  Hello,  World! "), "hello world")
        self.assertEqual(normalize(None), "")

    def test_variant_terms_detects_descriptors(self):
        self.assertEqual(variant_terms("Song (Slowed + Reverb)"), {"slowed", "reverb"})
        self.assertEqual(variant_terms("song sped up"), {"sped up"})
        self.assertEqual(variant_terms("original song"), set())


class RelevanceScoreTests(unittest.TestCase):
    def test_exact_title_match_outranks_partial(self):
        exact = track("Hello")
        partial = track("Hello World Tour Live")
        self.assertGreater(relevance_score("hello", exact), relevance_score("hello", partial))

    def test_artist_plus_title_beats_title_only(self):
        both = track("Hello", artist="Adele")
        other = track("Hello", artist="Someone Else")
        self.assertGreater(relevance_score("adele hello", both), relevance_score("adele hello", other))

    def test_word_order_does_not_break_the_match(self):
        self.assertGreater(relevance_score("adele hello", track("Hello", artist="Adele")),
                           relevance_score("adele hello", track("Goodbye", artist="Adele")))

    def test_unrequested_variant_is_penalised(self):
        plain = track("Hello")
        remix = track("Hello (Slowed + Reverb)")
        self.assertGreater(relevance_score("hello", plain), relevance_score("hello", remix))

    def test_requested_variant_is_rewarded(self):
        plain = track("Hello")
        remix = track("Hello (Slowed + Reverb)")
        self.assertGreater(relevance_score("hello slowed reverb", remix),
                           relevance_score("hello slowed reverb", plain))

    def test_noisy_title_is_penalised_against_clean_one(self):
        clean = track("Hello")
        noisy = track("Hello (Official Video) [4K] (Lyrics)")
        self.assertGreater(relevance_score("hello", clean), relevance_score("hello", noisy))

    def test_official_release_signal_breaks_ties(self):
        topic = track("Hello", music_score=5)
        random = track("Hello", music_score=0)
        self.assertGreater(relevance_score("hello", topic), relevance_score("hello", random))

    def test_empty_query_scores_zero(self):
        self.assertEqual(relevance_score("", track("Hello")), 0.0)


class RankResultsTests(unittest.TestCase):
    def test_exact_match_lands_in_top_three(self):
        query = "adele hello"
        tracks = [
            track("Hello Remix (sped up)"),
            track("Hello (Slowed)"),
            track("Adele Hello Live at Wembley"),
            track("Hello (Karaoke Version)"),
            track("Someone Like You", artist="Adele"),
            track("Hello", artist="Adele"),          # the exact match, worst position
            track("Hello World Documentary"),
        ]
        ranked = rank_results(query, tracks)
        self.assertEqual(ranked[0]["title"], "Hello")
        self.assertEqual(ranked[0]["artist"], "Adele")
        # the unrequested variants are below the plain/official matches
        titles = [t["title"] for t in ranked]
        self.assertLess(titles.index("Hello"), titles.index("Hello Remix (sped up)"))
        self.assertLess(titles.index("Hello"), titles.index("Hello (Karaoke Version)"))
        self.assertLess(titles.index("Hello"), titles.index("Adele Hello Live at Wembley"))

    def test_original_outranks_slowed_and_remix_for_plain_query(self):
        ranked = rank_results("artist song", [
            track("Artist - Song (Slowed + Reverb)"),
            track("Artist - Song (Remix)"),
            track("Artist - Song"),
        ])
        self.assertEqual([t["title"] for t in ranked][0], "Artist - Song")

    def test_stable_sort_keeps_provider_order_on_ties(self):
        first = track("Song One")
        second = track("Song Two")
        third = track("Song Three")
        ranked = rank_results("song", [first, second, third])
        self.assertEqual(ranked, [first, second, third])

    def test_empty_list_is_returned_as_is(self):
        self.assertEqual(rank_results("q", []), [])

    def test_ranking_is_deterministic(self):
        tracks = [track("Hello (Live)"), track("Hello"), track("Hello (Cover)")]
        self.assertEqual(rank_results("hello", tracks), rank_results("hello", tracks))


class IsExactMatchTests(unittest.TestCase):
    def test_exact_title(self):
        self.assertTrue(is_exact_match("hello", track("Hello")))

    def test_exact_artist_plus_title(self):
        self.assertTrue(is_exact_match("adele hello", track("Hello", artist="Adele")))

    def test_same_words_in_any_order(self):
        self.assertTrue(is_exact_match("world hello", track("Hello World", artist="")))

    def test_partial_is_not_exact(self):
        self.assertFalse(is_exact_match("hello", track("Goodbye")))
        self.assertFalse(is_exact_match("hello", track("Hello Live")))

    def test_empty_query_is_not_exact(self):
        self.assertFalse(is_exact_match("", track("Hello")))


class ProviderBonusTests(unittest.TestCase):
    """rank_results' provider_bonus: a SoundCloud preference that never hides relevance."""

    @staticmethod
    def _sc_bonus(track):
        return 20.0 if track.get("source") == "soundcloud" else 0.0

    def test_default_ranking_mixes_providers_by_relevance(self):
        weak_yt = track("Hello Live", source="youtube")
        exact_sc = track("Hello")
        ranked = rank_results("hello", [weak_yt, exact_sc])
        self.assertEqual([t["source"] for t in ranked], ["soundcloud", "youtube"])

    def test_bonus_breaks_a_tie_towards_the_preferred_provider(self):
        yt = track("Hello", source="youtube")
        sc = track("Hello")  # identical relevance
        # stable sort keeps the input order without a bonus …
        self.assertEqual(rank_results("hello", [yt, sc])[0]["source"], "youtube")
        # … and the SoundCloud copy of the same song wins with the bonus.
        ordered = rank_results("hello", [yt, sc], provider_bonus=self._sc_bonus)
        self.assertEqual(ordered[0]["source"], "soundcloud")
        self.assertEqual(ordered[1]["source"], "youtube")

    def test_bonus_does_not_outrank_a_clearly_better_match(self):
        exact_yt = track("Hello", source="youtube")
        weak_sc = track("Hello Live Remix Nightcore", source="soundcloud")
        ordered = rank_results("hello", [weak_sc, exact_yt], provider_bonus=self._sc_bonus)
        self.assertEqual(ordered[0]["id"], "Hello")
        self.assertEqual(ordered[0]["source"], "youtube")

    def test_empty_list_is_returned_as_is(self):
        self.assertEqual(rank_results("q", [], provider_bonus=self._sc_bonus), [])


class PinExactMatchTests(unittest.TestCase):
    def test_exact_match_below_top3_is_pulled_to_third(self):
        tracks = [track("Other A"), track("Other B"), track("Other C"), track("Hello")]
        pinned = pin_exact_match("hello", tracks)
        self.assertEqual([t["id"] for t in pinned][:3], ["Other A", "Other B", "Hello"])

    def test_exact_match_already_in_top3_stays(self):
        tracks = [track("Other A"), track("Hello"), track("Other B"), track("Other C")]
        self.assertEqual(pin_exact_match("hello", tracks), tracks)

    def test_no_exact_match_leaves_order_alone(self):
        tracks = [track("A"), track("B"), track("C"), track("D")]
        self.assertEqual(pin_exact_match("hello", tracks), tracks)

    def test_short_list_is_returned_as_is(self):
        tracks = [track("A"), track("B")]
        self.assertEqual(pin_exact_match("hello", tracks), tracks)

    def test_input_list_is_not_mutated(self):
        tracks = [track("A"), track("B"), track("C"), track("Hello")]
        pin_exact_match("hello", tracks)
        self.assertEqual(tracks[3]["id"], "Hello")

    def test_combined_pipeline_mixed_with_soundcloud_preference_and_top3_exact(self):
        # rank(+SoundCloud bonus) → pin: the same song's SoundCloud copy
        # leads, its YouTube copy follows right after (list stays mixed),
        # and an exact match can never fall out of the top-3.
        yt = track("Hello", id="yt1", source="youtube")
        sc_same = track("Hello")
        sc_other = track("Other Song")
        bonus = lambda t: 20.0 if t.get("source") == "soundcloud" else 0.0
        ordered = pin_exact_match(
            "hello", rank_results("hello", [sc_other, yt, sc_same], provider_bonus=bonus))
        self.assertEqual([t["id"] for t in ordered], ["Hello", "yt1", "Other Song"])

    def test_pin_keeps_an_exact_match_inside_top3_after_merge_ordering(self):
        # Merge interleaving (rank stubbed to identity) can bury the exact
        # YouTube match at4th — pin pulls it back to3rd.
        yt = track("Hello", id="yt1", source="youtube")
        sc = [track("Song One"), track("Song Two"), track("Song Three")]
        ordered = pin_exact_match("hello", [sc[0], sc[1], yt, sc[2]])
        self.assertEqual([t["id"] for t in ordered],
                         ["Song One", "Song Two", "yt1", "Song Three"])


if __name__ == "__main__":
    unittest.main()
