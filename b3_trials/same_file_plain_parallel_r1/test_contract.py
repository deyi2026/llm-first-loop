"""Contract tests for ``wordfreq.top_words`` and ``report.build_report``.

Runnable with pytest from the module directory: pytest test_contract.py
"""


from report import build_report
from wordfreq import top_words


def test_cross_module_contract_exact_text():
    """build_report output must match the documented format exactly."""
    text = "apple banana apple cherry banana apple"
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    assert build_report(text, n=3) == expected


def test_report_matches_direct_top_words_call():
    """Downstream must render exactly what the upstream API returns."""
    text = "one two two three three three four four four four"
    words = top_words(text, 10)
    assert words == [("four", 4), ("three", 3), ("two", 2), ("one", 1)]
    assert build_report(text, n=10) == "\n".join(
        ["TOP-WORDS"] + [f"{w}: {c}" for w, c in words]
    )


def test_empty_and_punctuation_only_input():
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ??? ... --- ,,, 123 4.5 :;=") == "TOP-WORDS"


def test_non_positive_n_yields_header_only():
    text = "repeat repeat repeat"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"


def test_tied_counts_break_alphabetically():
    text = "dog cat bird dog cat bird"
    assert top_words(text, 5) == [("bird", 2), ("cat", 2), ("dog", 2)]
    assert build_report(text, 5) == "TOP-WORDS\nbird: 2\ncat: 2\ndog: 2"


def test_casefold_merges_casing_variants():
    text = "MixedCase mixedcase MIXEDCASE plain"
    assert top_words(text, 5) == [("mixedcase", 3), ("plain", 1)]
    assert build_report(text) == "TOP-WORDS\nmixedcase: 3\nplain: 1"


def test_non_letters_separate_words():
    assert top_words("abc123abc 4x!x", 5) == [("abc", 2), ("x", 2)]
    assert build_report("abc123abc 4x!x", 5) == "TOP-WORDS\nabc: 2\nx: 2"


def test_n_caps_number_of_lines():
    text = "a b a c a b c c c"
    assert top_words(text, 2) == [("a", 3), ("c", 3)]
    assert build_report(text, 2) == "TOP-WORDS\na: 3\nc: 3"
