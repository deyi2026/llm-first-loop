"""Contract tests for the agent_a wordfreq + report module pair.

Covers the cross-module contract (report really calls wordfreq.top_words),
boundary conditions (empty / punctuation-only text, n <= 0), tie ordering
and case folding. Run with pytest.
"""

from __future__ import annotations

import os
import sys

# Make the parent package directory importable regardless of how this file
# is collected, so ``agent_a`` resolves as a package in all invocation modes.
_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from agent_a.report import build_report  # noqa: E402
from agent_a.wordfreq import top_words  # noqa: E402


def test_cross_module_contract_exact_text():
    """build_report must yield the exact full text: header + precise word lines."""
    text = "alpha beta alpha gamma beta alpha"
    # alpha=3, beta=2, gamma=1
    expected = "TOP-WORDS\nalpha: 3\nbeta: 2\ngamma: 1"
    assert build_report(text, 3) == expected


def test_report_consistent_with_direct_top_words_call():
    """Downstream output must equal what a direct upstream API call yields."""
    text = "the quick the fox"
    n = 2
    words = top_words(text, n)
    assert words == [("the", 2), ("fox", 1)]
    rebuilt = "\n".join(["TOP-WORDS"] + [f"{word}: {count}" for word, count in words])
    assert build_report(text, n) == rebuilt


def test_empty_and_punctuation_only_text():
    """No words at all -> the report is just the header line."""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ... 123 456 ??? ---") == "TOP-WORDS"


def test_non_positive_n_yields_header_only():
    """n <= 0 must produce the header-only report."""
    text = "apple apple banana"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []


def test_ties_sorted_alphabetically():
    """Equal counts must be ordered by ascending alphabetical word order."""
    text = "apple banana cherry date apple banana cherry date"
    assert top_words(text, 4) == [
        ("apple", 2),
        ("banana", 2),
        ("cherry", 2),
        ("date", 2),
    ]
    expected = "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 2\ndate: 2"
    assert build_report(text, 4) == expected


def test_case_insensitive_counting():
    """MixedCase and mixedcase must be counted as the same lowercase word."""
    text = "MixedCase mixedcase MIXEDCASE other MixedCase"
    assert top_words(text, 5) == [("mixedcase", 4), ("other", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4\nother: 1"


def test_digits_and_punctuation_separate_words():
    """Digits/punctuation split words: 'abc123def' contributes 'abc' and 'def'."""
    text = "abc123def abc-def...ghi abc def ghi"
    assert top_words(text, 3) == [("abc", 3), ("def", 3), ("ghi", 2)]


def test_n_limits_result_and_default_is_five():
    """n truncates the ranking; build_report defaults to n=5."""
    text = "one two three four five six seven"
    assert top_words(text, 2) == [("five", 1), ("four", 1)]
    assert top_words(text, 100) == [
        ("five", 1),
        ("four", 1),
        ("one", 1),
        ("seven", 1),
        ("six", 1),
        ("three", 1),
        ("two", 1),
    ]
    assert build_report(text) == "TOP-WORDS\nfive: 1\nfour: 1\none: 1\nseven: 1\nsix: 1"
