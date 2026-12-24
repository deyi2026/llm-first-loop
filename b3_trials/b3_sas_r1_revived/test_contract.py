"""Contract tests for the report -> wordfreq module pair.

Covers:
1. exact cross-module report text (character-by-character),
2. report output identical to a direct wordfreq.top_words call,
3. empty / all-separator input,
4. non-positive n,
5. tied counts resolved alphabetically,
6. case-insensitive (casefold) counting,
plus separator semantics and determinism.
"""

import report
import wordfreq


def test_cross_module_contract_exact_text():
    text = "Hello world, hello PYTHON! world world"
    # world=3, hello=2, python=1 -> count-descending order
    assert report.build_report(text, 3) == "TOP-WORDS\nworld: 3\nhello: 2\npython: 1"


def test_report_matches_top_words_direct_call():
    cases = [
        ("one two two three three three four four four four", 3),
        ("apple banana apple", 10),
        ("x", 1),
        ("Hello, HELLO hello!! world", 2),
    ]
    for text, n in cases:
        direct = wordfreq.top_words(text, n)
        expected = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in direct])
        assert report.build_report(text, n) == expected


def test_empty_or_all_separator_text_returns_header_only():
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("!!! ,,, ... 123 456") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    text = "alpha beta alpha"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -3) == "TOP-WORDS"


def test_tied_counts_sorted_alphabetically():
    text = "delta alpha charlie bravo alpha charlie bravo delta"
    # every word appears exactly twice -> full tie -> alphabetical order
    expected = "TOP-WORDS\nalpha: 2\nbravo: 2\ncharlie: 2\ndelta: 2"
    assert report.build_report(text, 4) == expected
    assert wordfreq.top_words(text, 4) == [
        ("alpha", 2),
        ("bravo", 2),
        ("charlie", 2),
        ("delta", 2),
    ]


def test_casefold_merges_counts():
    text = "MixedCase mixedcase MIXEDCASE MiXeDcAsE plain"
    assert report.build_report(text, 5) == "TOP-WORDS\nmixedcase: 4\nplain: 1"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 4), ("plain", 1)]


def test_digits_and_punctuation_act_as_separators():
    assert wordfreq.top_words("abc123def", 5) == [("abc", 1), ("def", 1)]
    assert report.build_report("e-mail e-mail", 5) == "TOP-WORDS\ne: 2\nmail: 2"


def test_determinism_and_default_n():
    text = "b a b a c"
    first = report.build_report(text)
    second = report.build_report(text)
    assert first == second
    assert first == "TOP-WORDS\na: 2\nb: 2\nc: 1"
