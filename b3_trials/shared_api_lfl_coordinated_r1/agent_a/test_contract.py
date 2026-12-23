"""Independent contract tests for the agent_a wordfreq/report pair.

Covers the cross-module contract (char-exact report text), the proof that
report is a pure rendering of wordfreq.top_words output, error/boundary
behaviour, alphabetical tie-breaking and case folding. Designed to be run
with pytest by the parent session, e.g.:

    python -m pytest test_contract.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report
import wordfreq


def test_cross_module_contract_exact_text() -> None:
    """Known input must render char-exact: header line plus per-word lines."""
    text = "alpha beta beta gamma gamma gamma"
    expected = "TOP-WORDS\ngamma: 3\nbeta: 2\nalpha: 1"
    actual = report.build_report(text, 3)
    assert actual == expected, repr(actual)
    assert actual.startswith("TOP-WORDS\n")


def test_report_is_exact_rendering_of_top_words() -> None:
    """build_report output must be a pure rendering of wordfreq.top_words output."""
    text = "one two two three three three four four four four"
    top = wordfreq.top_words(text, 5)
    rendered = "TOP-WORDS\n" + "\n".join(f"{w}: {c}" for w, c in top)
    assert report.build_report(text) == rendered
    # independent spot check of the known ordering
    assert report.build_report(text) == "TOP-WORDS\nfour: 4\nthree: 3\ntwo: 2\none: 1"


def test_empty_or_separator_only_text() -> None:
    """Empty, punctuation-only and digit-only inputs yield header only."""
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("!!! ... ??? ,,, ---") == "TOP-WORDS"
    assert report.build_report("123 456 789") == "TOP-WORDS"
    assert wordfreq.top_words("", 5) == []
    assert wordfreq.top_words("... !!!", 5) == []


def test_non_positive_n() -> None:
    """n <= 0 yields no entries at either layer."""
    text = "repeat repeat repeat"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -2) == "TOP-WORDS"
    assert wordfreq.top_words(text, 0) == []
    assert wordfreq.top_words(text, -2) == []


def test_ties_break_alphabetically() -> None:
    """Equal counts must be ordered by ascending word (stable order)."""
    text = "pear apple pear apple lemon lemon"
    assert wordfreq.top_words(text, 3) == [("apple", 2), ("lemon", 2), ("pear", 2)]
    assert report.build_report(text, 3) == "TOP-WORDS\napple: 2\nlemon: 2\npear: 2"


def test_casefold_merges_counts() -> None:
    """MixedCase and mixedcase collapse into one lowercase counter."""
    text = "MixedCase mixedcase MIXEDCASE MiXeDcAsE"
    assert wordfreq.top_words(text, 1) == [("mixedcase", 4)]
    assert report.build_report(text, 1) == "TOP-WORDS\nmixedcase: 4"


def test_non_letters_are_separators() -> None:
    """Digits/punctuation split words: don't -> don|t, abc123def -> abc|def."""
    text = "don't abc123def"
    assert wordfreq.top_words(text, 10) == [
        ("abc", 1), ("def", 1), ("don", 1), ("t", 1),
    ]
    assert report.build_report(text, 4) == "TOP-WORDS\nabc: 1\ndef: 1\ndon: 1\nt: 1"
