r"""Contract tests for b3_trials/same_file_plain_parallel_r2.

Covers the upstream/downstream contract between ``wordfreq.top_words``
and ``report.build_report``, plus edge cases (empty / all-separator
input, ``n <= 0``, frequency ties, case folding).  Runnable with
pytest or ``python -m unittest test_contract``.
"""

from __future__ import annotations

import unittest

import report
import wordfreq


class TestTopWordsBasics(unittest.TestCase):
    """Upstream module behaviour."""

    def test_ascii_tokenization_digits_punct_as_separators(self) -> None:
        self.assertEqual(
            wordfreq.top_words("alpha, beta1gamma  alpha!!42beta", 10),
            [("alpha", 2), ("beta", 2), ("gamma", 1)],
        )

    def test_empty_and_all_separator_text(self) -> None:
        self.assertEqual(wordfreq.top_words("", 5), [])
        self.assertEqual(wordfreq.top_words(" 123 !!! ... ,, ; ;", 5), [])

    def test_n_not_positive_returns_empty(self) -> None:
        self.assertEqual(wordfreq.top_words("alpha beta", 0), [])
        self.assertEqual(wordfreq.top_words("alpha beta", -3), [])

    def test_casefold_merges_counts_across_casing(self) -> None:
        self.assertEqual(
            wordfreq.top_words("MixedCase mixedcase MIXEDCASE MiXeDcAsE", 1),
            [("mixedcase", 4)],
        )


class TestBuildReportContract(unittest.TestCase):
    """Cross-module contract: report -> wordfreq.top_words."""

    def test_report_module_imports_upstream_wordfreq(self) -> None:
        # Downstream must be wired to *this* wordfreq module object.
        self.assertIs(report.wordfreq, wordfreq)

    def test_full_text_exact_render(self) -> None:
        text = "Red fish blue fish red fish"
        expected = "TOP-WORDS\nfish: 3\nred: 2\nblue: 1"
        self.assertEqual(report.build_report(text, 3), expected)

    def test_report_output_matches_direct_top_words_call(self) -> None:
        text = "one two two three three three one four"
        n = 2
        direct = wordfreq.top_words(text, n)
        expected = "\n".join(
            ["TOP-WORDS"] + [f"{word}: {count}" for word, count in direct]
        )
        self.assertEqual(report.build_report(text, n), expected)

    def test_empty_and_punct_only_report_is_header_only(self) -> None:
        self.assertEqual(report.build_report(""), "TOP-WORDS")
        self.assertEqual(report.build_report("!!! ??? ... 123 ,,, ;;;"), "TOP-WORDS")

    def test_n_zero_and_negative_report_is_header_only(self) -> None:
        self.assertEqual(report.build_report("word word word", 0), "TOP-WORDS")
        self.assertEqual(report.build_report("word word word", -7), "TOP-WORDS")

    def test_tied_counts_sorted_alphabetically(self) -> None:
        text = "delta alpha charlie alpha charlie delta"
        self.assertEqual(
            report.build_report(text, 3),
            "TOP-WORDS\nalpha: 2\ncharlie: 2\ndelta: 2",
        )

    def test_report_deterministic_and_no_trailing_newline(self) -> None:
        text = "echo echo delta"
        once = report.build_report(text, 5)
        self.assertEqual(once, report.build_report(text, 5))
        self.assertFalse(once.endswith("\n"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
