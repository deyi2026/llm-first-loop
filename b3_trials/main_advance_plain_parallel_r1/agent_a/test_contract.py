"""Contract tests for wordfreq.py (upstream) and report.py (downstream).

Covers the cross-module contract, boundary inputs, tie-breaking and
case-folding behaviour required by the trial spec.
"""

from b3_trials.main_advance_plain_parallel_r1.agent_a.report import build_report
from b3_trials.main_advance_plain_parallel_r1.agent_a.wordfreq import top_words


def test_cross_module_contract_exact_text():
    """Known input -> exact full report text, asserted char by char."""
    text = "Hello, hello world! WORLD."
    # casefold: Hello(1)+hello(1)=2, world+WORLD(2)=2; correct expectation below
    expected = "TOP-WORDS\nhello: 2\nworld: 2"
    actual = build_report(text, 5)
    assert list(actual) == list(expected)  # char-by-char identity
    assert actual.startswith("TOP-WORDS")
    assert not actual.endswith("\n")


def test_report_output_matches_direct_top_words_call():
    """Downstream output must equal a direct call of the upstream API."""
    samples = [
        "one two two three three three",
        "Alpha, beta! ALPHA beta gamma",
        "x9y8z7 x9y8z7 end",
    ]
    for text in samples:
        words = top_words(text, 5)
        expected = "\n".join(
            ["TOP-WORDS"] + [f"{word}: {count}" for word, count in words]
        )
        assert build_report(text, 5) == expected


def test_empty_and_separator_only_text():
    """Empty text / all-separator text -> bare header."""
    assert build_report("") == "TOP-WORDS"
    assert build_report("   ") == "TOP-WORDS"
    assert build_report("!!! ??? ... ;;; ---") == "TOP-WORDS"
    assert top_words("", 5) == []
    assert top_words("123 456 !!!", 5) == []


def test_non_positive_n_returns_header_only():
    """n <= 0 -> bare header regardless of text."""
    assert build_report("alpha beta alpha", 0) == "TOP-WORDS"
    assert build_report("alpha beta alpha", -3) == "TOP-WORDS"
    assert top_words("alpha beta alpha", 0) == []
    assert top_words("alpha beta alpha", -1) == []


def test_ties_break_alphabetically_ascending():
    """Equal counts are ordered by ascending word (stable order)."""
    text = "cherry apple banana apple cherry banana"
    assert top_words(text, 3) == [("apple", 2), ("banana", 2), ("cherry", 2)]
    expected = "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 2"
    assert build_report(text, 3) == expected


def test_casefold_merges_counts_and_returns_lowercase():
    """MixedCase / MIXEDCASE / mixedcase collapse into one lowercase count."""
    assert top_words("MixedCase MIXEDCASE mixedcase", 5) == [("mixedcase", 3)]
    expected = "TOP-WORDS\nmixedcase: 3"
    assert build_report("MixedCase MIXEDCASE mixedcase", 5) == expected


def test_digits_and_punctuation_split_words():
    """Digits/punctuation break words: 'abc123def' is two words, don't -> don + t."""
    assert top_words("abc123def", 5) == [("abc", 1), ("def", 1)]
    assert top_words("don't", 5) == [("don", 1), ("t", 1)]


def test_n_limits_result_and_is_deterministic():
    """n truncates ranked output; repeated calls are deterministic."""
    text = "b a c a b"
    assert top_words(text, 2) == [("a", 2), ("b", 2)]
    first = build_report(text, 2)
    assert first == "TOP-WORDS\na: 2\nb: 2"
    assert build_report(text, 2) == first
    assert top_words(text, 2) == top_words(text, 2)
