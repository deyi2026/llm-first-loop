"""Contract tests for agent_b: report.build_report built on wordfreq.top_words.

Run by the parent session (pytest); this file only defines the cases.
"""

from report import build_report
from wordfreq import top_words


def test_cross_module_full_text_exact():
    # 1) Cross-module contract: exact, character-by-character full text.
    text = "apple banana apple cherry banana apple"
    assert build_report(text) == (
        "TOP-WORDS\n"
        "apple: 3\n"
        "banana: 2\n"
        "cherry: 1"
    )


def test_report_matches_direct_top_words_call():
    # 2) Downstream really calls upstream API: report lines must equal
    #    exactly what top_words returns (for several n, incl. edge n).
    text = "gamma alpha gamma beta alpha gamma delta beta"
    for n in (0, 1, 2, 3, 5, 10, -1):
        expected_lines = ["TOP-WORDS"]
        expected_lines.extend(f"{w}: {c}" for w, c in top_words(text, n))
        assert build_report(text, n) == "\n".join(expected_lines)


def test_empty_and_punctuation_only():
    # 3) Empty text / all-punctuation / digits-only -> header only.
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ??? ,,, ;;;") == "TOP-WORDS"
    assert build_report("42 17 3.14 --") == "TOP-WORDS"


def test_non_positive_n():
    # 4) n <= 0 -> header only; top_words agrees with [].
    text = "hello world hello"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []


def test_ties_are_alphabetical():
    # 5) Equal counts are ordered alphabetically (stable order proof).
    text = "pear fig plum fig pear plum plum fig pear"
    assert build_report(text) == (
        "TOP-WORDS\n"
        "fig: 3\n"
        "pear: 3\n"
        "plum: 3"
    )
    assert top_words(text, 2) == [("fig", 3), ("pear", 3)]


def test_casefold_merges_counts():
    # 6) Case folding: MixedCase / mixedcase / MIXEDCASE count as one word.
    text = "MixedCase mixedcase MIXEDCASE MixedCase"
    assert build_report(text) == "TOP-WORDS\nmixedcase: 4"
    assert top_words("MixedCase x", 5) == [("mixedcase", 1), ("x", 1)]


def test_n_limits_report_lines():
    # Bonus: n truncates the report to exactly n word lines.
    text = "a b b c c c d d d d"
    assert build_report(text, 2) == "TOP-WORDS\nd: 4\nc: 3"


def test_separators_split_words():
    # Bonus: digits/punctuation inside a token split it; ties alphabetical.
    assert top_words("it's2cool", 5) == [("cool", 1), ("it", 1), ("s", 1)]
    assert top_words("e5e-mail", 5) == [("e", 2), ("mail", 1)]


def test_deterministic_same_input_same_output():
    # Bonus: determinism and no trailing newline.
    text = "one two one three two one"
    first = build_report(text, 3)
    assert first == build_report(text, 3)
    assert first == "TOP-WORDS\none: 3\ntwo: 2\nthree: 1"
    assert not first.endswith("\n")
