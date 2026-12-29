"""Cross-module contract tests for wordfreq (upstream) and report (downstream).

Executed by the parent session with pytest; every test pins exact output
so any behaviour change in either module fails loudly.
"""

from __future__ import annotations

from report import build_report
from wordfreq import top_words


def test_1_full_contract_exact_text():
    """build_report returns the exact full text: header plus precise word lines."""
    text = "apple banana apple cherry banana apple"  # apple=3, banana=2, cherry=1
    assert build_report(text, 3) == "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"


def test_2_report_agrees_with_top_words():
    """build_report equals TOP-WORDS + top_words pairs: proof downstream calls upstream API."""
    text = "one two two three three three four four four four"
    expected_pairs = top_words(text, 10)
    assert expected_pairs == [("four", 4), ("three", 3), ("two", 2), ("one", 1)]
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in expected_pairs)
    assert build_report(text, 10) == "\n".join(lines)


def test_3_empty_and_punctuation_only():
    """Empty text or punctuation/digits-only input yields the bare header."""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ??? ... 123 42") == "TOP-WORDS"


def test_4_non_positive_n():
    """n <= 0 yields the bare header regardless of text content."""
    text = "repeat repeat words"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"


def test_5_ties_broken_alphabetically():
    """Equal counts are ordered by ascending word (stable order)."""
    text = "zeta alpha mid zeta mid alpha"  # all three count 2
    assert top_words(text, 3) == [("alpha", 2), ("mid", 2), ("zeta", 2)]
    assert build_report(text, 3) == "TOP-WORDS\nalpha: 2\nmid: 2\nzeta: 2"


def test_6_casefold_merges_counts():
    """MixedCase and mixedcase merge into one lowercase count."""
    text = "MixedCase MIXEDCASE mixedcase MixedCase mixed"
    assert top_words(text, 5) == [("mixedcase", 4), ("mixed", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4\nmixed: 1"


def test_7_digits_act_as_separators():
    """Digits split words: abc123abc counts as two abc tokens."""
    text = "abc123abc abc def"
    assert top_words(text, 5) == [("abc", 3), ("def", 1)]
    assert build_report(text, 2) == "TOP-WORDS\nabc: 3\ndef: 1"


def test_8_n_truncates_output():
    """n caps the number of reported words (d=3; a/b/c tied at 2, alphabetical)."""
    text = "d c b a d c b a d"
    assert top_words(text, 2) == [("d", 3), ("a", 2)]
    assert build_report(text, 2) == "TOP-WORDS\nd: 3\na: 2"
