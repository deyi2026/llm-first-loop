"""Contract tests for the wordfreq -> report module pair.

Covers the delegated acceptance items:
1. exact cross-module report text (char-by-char),
2. report consistency with a direct ``top_words`` call,
3. empty / punctuation-only input,
4. non-positive ``n``,
5. alphabetical tie-breaking on equal counts,
6. case folding merges counts,
plus digit separators and ``n``-limited output as extra edge cases.
"""

import report
import wordfreq


def test_build_report_exact_text():
    text = "Hello world, hello PYTHON! world... world?"
    expected = "TOP-WORDS\nworld: 3\nhello: 2\npython: 1"
    assert report.build_report(text) == expected


def test_report_matches_direct_top_words_call():
    text = "alpha beta alpha gamma beta alpha delta"
    top = wordfreq.top_words(text, 10)
    rendered = report.build_report(text, 10).split("\n")
    assert rendered[0] == "TOP-WORDS"
    assert rendered[1:] == [f"{word}: {count}" for word, count in top]


def test_empty_text_and_punctuation_only():
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("!!! ... ,,, --- ; ; ;") == "TOP-WORDS"
    assert report.build_report("123 456 789") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    text = "apple banana apple"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -1) == "TOP-WORDS"


def test_ties_sorted_alphabetically():
    text = "zebra apple mango zebra apple mango"
    expected = "TOP-WORDS\napple: 2\nmango: 2\nzebra: 2"
    assert report.build_report(text, 3) == expected


def test_case_folding_merges_counts():
    text = "MixedCase mixedcase MIXEDCASE MixedCase"
    expected = "TOP-WORDS\nmixedcase: 4"
    assert report.build_report(text) == expected


def test_digits_act_as_separators():
    text = "abc123abc abc"
    assert report.build_report(text, 3) == "TOP-WORDS\nabc: 3"


def test_n_limits_report_length():
    text = "a b a c a b"
    assert wordfreq.top_words(text, 2) == [("a", 3), ("b", 2)]
    assert report.build_report(text, 2) == "TOP-WORDS\na: 3\nb: 2"
