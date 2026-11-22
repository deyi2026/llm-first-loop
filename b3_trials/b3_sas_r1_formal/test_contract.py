"""Contract tests for the wordfreq -> report module pair.

Covered contract points:
1. cross-module exact-text agreement on a known input
2. build_report == direct wordfreq.top_words call (same (word, count) pairs)
3. build_report really delegates to the imported wordfreq.top_words
4. empty / punctuation-only text -> "TOP-WORDS"
5. n <= 0 -> "TOP-WORDS"
6. equal-frequency words break ties alphabetically
7. case folding merges MixedCase / mixedcase counts
8. digits and symbols are separators
9. deterministic output without trailing newline
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wordfreq
from report import build_report


def test_known_input_exact_full_text():
    """Header plus exact per-word lines, asserted char-for-char."""
    text = "apple banana apple cherry banana apple"
    assert build_report(text, 2) == "TOP-WORDS\napple: 3\nbanana: 2"


def test_report_matches_direct_top_words_call():
    """Downstream output equals a direct upstream API call, pair by pair."""
    text = "alpha beta beta gamma gamma gamma delta"
    direct = wordfreq.top_words(text, 3)
    rendered = "TOP-WORDS\n" + "\n".join(f"{w}: {c}" for w, c in direct)
    report = build_report(text, 3)
    assert report == rendered
    pairs = [(line.rsplit(": ", 1)[0], int(line.rsplit(": ", 1)[1]))
             for line in report.splitlines()[1:]]
    assert pairs == direct


def test_build_report_delegates_to_top_words(monkeypatch):
    """Spy proof: report.py calls the wordfreq.top_words it imported."""
    observed = []

    def spy(text, n):
        observed.append((text, n))
        return [("zzz", 9)]

    monkeypatch.setattr(wordfreq, "top_words", spy)
    out = build_report("anything", 1)
    assert observed == [("anything", 1)]
    assert out == "TOP-WORDS\nzzz: 9"


def test_empty_and_punctuation_only_text():
    assert build_report("", 5) == "TOP-WORDS"
    assert build_report("!!! ??? ,,, ... ---", 5) == "TOP-WORDS"
    assert build_report(" \t\r\n ", 2) == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    text = "hello world hello"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"


def test_ties_break_alphabetically():
    """Equal counts keep ascending alphabetical order."""
    text = "zeta alpha zeta beta alpha beta"
    assert build_report(text, 5) == "TOP-WORDS\nalpha: 2\nbeta: 2\nzeta: 2"


def test_case_folding_merges_counts():
    text = "MixedCase mixedcase MIXEDCASE MixedCase"
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 4)]


def test_digits_and_symbols_are_separators():
    text = "abc123abc"
    assert build_report(text, 10) == "TOP-WORDS\nabc: 2"


def test_deterministic_and_no_trailing_newline():
    text = "dog cat dog cat dog mouse"
    first = build_report(text, 3)
    assert first == build_report(text, 3)
    assert first == "TOP-WORDS\ndog: 3\ncat: 2\nmouse: 1"
    assert not first.endswith("\n")
