"""Contract tests for wordfreq.top_words <-> report.build_report.

Plain pytest functions; the two modules live next to this file, so the
same-directory imports below work both under pytest's default rootdir
insertion and when pytest is started inside this directory.
"""

from __future__ import annotations

from report import build_report
from wordfreq import top_words


def test_cross_module_contract_exact_text():
    # Required case 1: full exact (character-by-character) report text.
    text = "Hello world, hello PYTHON! world... world"
    expected = "TOP-WORDS\nworld: 3\nhello: 2\npython: 1"
    assert build_report(text, 5) == expected


def test_report_matches_top_words_directly():
    # Required case 2: downstream output must equal the upstream API
    # result, proving report really calls wordfreq.top_words.
    samples = [
        "Alpha beta gamma alpha beta alpha",
        "one1two2three3 one two three one two one",
        "Zebra mango zebra MANGO Apple apple",
        "",
        "!!! ...",
    ]
    for text in samples:
        top = top_words(text, 5)
        assert build_report(text, 5) == "TOP-WORDS" + "".join(
            f"\n{w}: {c}" for w, c in top
        )


def test_empty_and_separator_only_inputs():
    # Required case 3: header-only report for empty / separator-only text.
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ... ;;; ---") == "TOP-WORDS"
    assert build_report("123 456 789") == "TOP-WORDS"
    assert top_words("", 5) == []
    assert top_words("!!! ...", 5) == []


def test_non_positive_n_returns_header_only():
    # Required case 4: n <= 0 yields the bare header.
    text = "repeat repeat repeat"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_ties_break_in_alphabetical_order():
    # Required case 5: equal counts sort alphabetically ascending.
    text = "zebra apple mango zebra apple mango"
    expected = "TOP-WORDS\napple: 2\nmango: 2\nzebra: 2"
    assert build_report(text, 5) == expected
    assert top_words(text, 5) == [("apple", 2), ("mango", 2), ("zebra", 2)]
    assert top_words("delta bravo charlie alpha", 10) == [
        ("alpha", 1),
        ("bravo", 1),
        ("charlie", 1),
        ("delta", 1),
    ]


def test_casefold_merges_counts():
    # Required case 6: MixedCase and mixedcase count as one word.
    text = "MixedCase mixedcase MIXEDCASE"
    assert top_words(text, 5) == [("mixedcase", 3)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 3"
    assert top_words("Ab AB ab aB", 5) == [("ab", 4)]


def test_digits_and_punctuation_are_separators():
    text = "abc123def,abc!def?abc"
    assert top_words(text, 5) == [("abc", 3), ("def", 2)]
    assert "abc123def" not in [w for w, _ in top_words(text, 5)]


def test_n_limits_result_size():
    text = "a b b c c c d d d d"
    assert top_words(text, 2) == [("d", 4), ("c", 3)]
    assert len(top_words(text, 3)) == 3
    assert build_report(text, 2) == "TOP-WORDS\nd: 4\nc: 3"


def test_deterministic_output():
    text = "loop loop LOOP loop"
    first = build_report(text, 5)
    second = build_report(text, 5)
    assert first == second
    assert not first.endswith("\n")
    assert "\n".join(first.split("\n")) == first
