"""Contract tests for agent_b.wordfreq and agent_b.report.

Covers the cross-module contract: report.build_report must really call
wordfreq.top_words, and both modules must agree on ordering, tie-breaks,
case folding, and the empty / n<=0 edge cases.
"""

from __future__ import annotations

try:
    from agent_b import wordfreq
    from agent_b.report import build_report
except ImportError:
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from agent_b import wordfreq
    from agent_b.report import build_report


def test_cross_module_contract_exact_text():
    text = "alpha beta beta gamma gamma gamma delta"
    assert build_report(text, 3) == "TOP-WORDS\ngamma: 3\nbeta: 2\nalpha: 1"


def test_report_output_matches_top_words_direct_call():
    text = "one two two three three three four"
    assert wordfreq.top_words(text, 2) == [("three", 3), ("two", 2)]
    expected = "TOP-WORDS\n" + "\n".join(
        f"{word}: {count}" for word, count in wordfreq.top_words(text, 2)
    )
    assert build_report(text, 2) == expected


def test_empty_and_separator_only_text():
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ??? ,,, ...") == "TOP-WORDS"
    assert build_report(" \t\n\r  ") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    text = "apple banana cherry"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -2) == "TOP-WORDS"
    assert wordfreq.top_words(text, 0) == []


def test_ties_break_alphabetically():
    text = "dog cat bird fish dog cat bird"
    assert wordfreq.top_words(text, 4) == [
        ("bird", 2),
        ("cat", 2),
        ("dog", 2),
        ("fish", 1),
    ]
    assert build_report(text, 4) == "TOP-WORDS\nbird: 2\ncat: 2\ndog: 2\nfish: 1"


def test_casefold_merges_counts_and_returns_lowercase():
    text = "MixedCase mixedcase MIXEDCASE mixedcase"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 4)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4"


def test_digits_and_punctuation_act_as_separators():
    text = "abc123abc, ABC! abc ...456..."
    assert wordfreq.top_words(text, 3) == [("abc", 4)]
    assert build_report(text, 3) == "TOP-WORDS\nabc: 4"


def test_deterministic_output_and_n_limits():
    text = "b b b a a c"
    assert build_report(text, 2) == "TOP-WORDS\nb: 3\na: 2"
    assert build_report(text, 2) == build_report(text, 2)
    assert build_report(text, 1) == "TOP-WORDS\nb: 3"
