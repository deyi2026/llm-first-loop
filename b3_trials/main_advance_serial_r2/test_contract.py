"""Contract tests binding report.py to wordfreq.py.

Executed by the parent session via pytest. The suite covers the cross-module
contract plus edge cases: empty/separator-only input, n <= 0, tie ordering,
case folding, determinism and tokenization boundaries.
"""

import wordfreq
from report import build_report
from wordfreq import top_words


def test_build_report_exact_text_contract():
    """Known input must produce the exact full report text."""
    text = "alpha beta alpha gamma beta alpha"
    expected = "TOP-WORDS\nalpha: 3\nbeta: 2\ngamma: 1"
    assert build_report(text) == expected


def test_report_consistent_with_top_words_direct_call():
    """build_report output must match a direct top_words call exactly."""
    text = "one two two three three three four four"
    ranked = top_words(text, 4)
    assert ranked == [("three", 3), ("four", 2), ("two", 2), ("one", 1)]
    expected = "TOP-WORDS\n" + "\n".join(f"{w}: {c}" for w, c in ranked)
    assert build_report(text, 4) == expected


def test_report_really_calls_wordfreq_top_words(monkeypatch):
    """Delegation proof: build_report must route through wordfreq.top_words."""
    calls = []

    def fake_top_words(text, n):
        calls.append((text, n))
        return [("stub", 7)]

    monkeypatch.setattr(wordfreq, "top_words", fake_top_words)
    assert build_report("delegation-probe", 3) == "TOP-WORDS\nstub: 7"
    assert calls == [("delegation-probe", 3)]


def test_empty_and_separator_only_text():
    """Empty or separator-only input yields just the header line."""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ... 123 42") == "TOP-WORDS"
    assert top_words("", 5) == []
    assert top_words("!!! ... ???", 5) == []


def test_non_positive_n():
    """n <= 0 yields just the header line."""
    text = "repeat repeat once"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_ties_break_alphabetically():
    """Equal counts are ordered alphabetically, so order is stable."""
    text = "delta alpha charlie bravo delta alpha charlie bravo"
    expected = [("alpha", 2), ("bravo", 2), ("charlie", 2), ("delta", 2)]
    assert top_words(text, 4) == expected
    assert build_report(text, 4) == (
        "TOP-WORDS\nalpha: 2\nbravo: 2\ncharlie: 2\ndelta: 2"
    )


def test_casefold_merges_counts():
    """Mixed-case spellings merge into one lowercase word."""
    text = "MixedCase MIXEDCASE mixedcase MixedCase mixed"
    assert top_words(text, 5) == [("mixedcase", 4), ("mixed", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4\nmixed: 1"


def test_output_deterministic_header_first_no_trailing_newline():
    """Same input gives the same output; header first; no trailing newline."""
    text = "b a b a c b"
    first = build_report(text, 2)
    assert first == build_report(text, 2)
    assert first == "TOP-WORDS\nb: 3\na: 2"
    assert first.splitlines()[0] == "TOP-WORDS"
    assert not first.endswith("\n")


def test_digits_and_non_ascii_are_separators():
    """Digits, punctuation and non-ASCII letters split words."""
    text = "abc123abc def456 789ghi äbc abc"
    assert top_words(text, 4) == [("abc", 3), ("bc", 1), ("def", 1), ("ghi", 1)]
