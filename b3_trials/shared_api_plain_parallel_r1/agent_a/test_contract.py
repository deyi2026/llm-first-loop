"""Contract tests for the wordfreq <-> report module pair.

Runs under both pytest and unittest. Cases cover:
  1. cross-module contract (exact character-by-character report text)
  2. report output identical to direct top_words calls (proof that the
     downstream module really speaks the upstream API)
  3. empty / punctuation-only text
  4. n <= 0
  5. frequency ties broken alphabetically
  6. case-folding merges MixedCase / mixedcase counts
plus n-truncation and separator semantics.
"""

import unittest

import report
import wordfreq


class TestCrossModuleContract(unittest.TestCase):
    def test_full_report_matches_exact_text(self):
        """Case 1: exact char-by-char contract for a known input."""
        text = "apple banana apple cherry banana apple"
        expected = (
            "TOP-WORDS\n"
            "apple: 3\n"
            "banana: 2\n"
            "cherry: 1"
        )
        actual = report.build_report(text, 3)
        self.assertEqual(actual, expected)
        self.assertTrue(actual.startswith("TOP-WORDS\n"))
        self.assertFalse(actual.endswith("\n"))

    def test_report_matches_direct_top_words_calls(self):
        """Case 2: report output == literal rendering of direct top_words."""
        text = "one two two three three three x y"
        for n in (1, 2, 5):
            direct = wordfreq.top_words(text, n)
            rebuilt = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in direct])
            self.assertEqual(
                report.build_report(text, n),
                rebuilt,
                msg=f"mismatch between report and direct top_words at n={n}",
            )

    def test_empty_and_punctuation_only_text(self):
        """Case 3: empty / all-separator text -> just the header."""
        self.assertEqual(report.build_report(""), "TOP-WORDS")
        self.assertEqual(report.build_report("!!! ,,, ... 123 42  \n\t"), "TOP-WORDS")
        self.assertEqual(wordfreq.top_words("", 5), [])
        self.assertEqual(wordfreq.top_words("!!! ,,, ... 123", 5), [])

    def test_nonpositive_n_returns_header_only(self):
        """Case 4: n <= 0 -> header only."""
        text = "alpha beta alpha"
        self.assertEqual(report.build_report(text, 0), "TOP-WORDS")
        self.assertEqual(report.build_report(text, -3), "TOP-WORDS")
        self.assertEqual(wordfreq.top_words(text, 0), [])
        self.assertEqual(wordfreq.top_words(text, -1), [])

    def test_frequency_ties_sorted_alphabetically(self):
        """Case 5: equal counts break alphabetical (ascending)."""
        text = "delta charlie bravo alpha delta charlie bravo alpha"
        self.assertEqual(
            wordfreq.top_words(text, 4),
            [("alpha", 2), ("bravo", 2), ("charlie", 2), ("delta", 2)],
        )
        self.assertEqual(
            report.build_report(text, 4),
            "TOP-WORDS\nalpha: 2\nbravo: 2\ncharlie: 2\ndelta: 2",
        )

    def test_casefold_merges_counts(self):
        """Case 6: MixedCase and mixedcase merge into one lowercase count."""
        text = "MixedCase mixedcase MIXEDCASE MixedCase"
        self.assertEqual(wordfreq.top_words(text, 5), [("mixedcase", 4)])
        self.assertEqual(report.build_report(text, 5), "TOP-WORDS\nmixedcase: 4")

    def test_n_limits_output_length(self):
        text = "b a b a c c b"  # b:3, a:2, c:2 (a before c on ties)
        self.assertEqual(wordfreq.top_words(text, 1), [("b", 3)])
        self.assertEqual(wordfreq.top_words(text, 2), [("b", 3), ("a", 2)])
        self.assertEqual(report.build_report(text, 1), "TOP-WORDS\nb: 3")

    def test_separators_split_words(self):
        """Digits/punctuation/non-letters all split tokens."""
        text = "abc123abc don't stop-stop"
        self.assertEqual(
            wordfreq.top_words(text, 10),
            [("abc", 2), ("stop", 2), ("don", 1), ("t", 1)],
        )


if __name__ == "__main__":
    unittest.main()
