"""Relevance ranking tests (ranking.py + search_tracks integration).

The user-facing promise: the track they asked for is in the top-3 (usually
first), and unrequested remix/slowed/live edits sit below plain originals.
"""
import unittest

from ranking import (normalize, tokens, variant_terms, relevance_score, rank_results,
                     is_exact_match, prefer_provider, pin_exact_match)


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


class PreferProviderTests(unittest.TestCase):
    def test_soundcloud_leads_when_present(self):
        yt = track("Hello", source="youtube")
        sc_one, sc_two = track("Hello Live"), track("Hello Remix")
        ordered = prefer_provider([yt, sc_one, sc_two])
        self.assertEqual([t["id"] for t in ordered], ["Hello Live", "Hello Remix", "Hello"])

    def test_order_inside_each_group_is_preserved(self):
        yt_one = track("A", source="youtube")
        yt_two = track("B", source="youtube")
        sc_one = track("C")
        sc_two = track("D")
        ordered = prefer_provider([yt_one, sc_one, yt_two, sc_two])
        self.assertEqual([t["id"] for t in ordered], ["C", "D", "A", "B"])

    def test_without_soundcloud_the_order_is_untouched(self):
        tracks = [track("A", source="youtube"), track("B", source="youtube")]
        self.assertEqual(prefer_provider(tracks), tracks)

    def test_missing_source_counts_as_fallback(self):
        anonymous = {"id": "x", "title": "X"}
        ordered = prefer_provider([anonymous, track("Y")])
        self.assertEqual([t["id"] for t in ordered], ["Y", "x"])

    def test_empty_list_is_returned_as_is(self):
        self.assertEqual(prefer_provider([]), [])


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

    def test_combined_pipeline_soundcloud_first_with_top3_exact(self):
        # rank → prefer → pin: SoundCloud leads, the exact YouTube match is
        # pinned to3rd place instead of being buried under SC results.
        yt = track("Hello", source="youtube")
        sc = [track("Hello Live"), track("Hello Remix"), track("Hello Cover")]
        ordered = pin_exact_match("hello", prefer_provider(rank_results("hello", [yt] + sc)))
        self.assertEqual([t["id"] for t in ordered],
                         ["Hello Live", "Hello Remix", "Hello", "Hello Cover"])


if __name__ == "__main__":
    unittest.main()
