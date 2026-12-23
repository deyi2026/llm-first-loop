"""Contract tests for the wordfreq -> report module pair.

Run from this directory: pytest test_contract.py
(Plain asserts only -- the module also runs under bare ``python``.)

Coverage map -- the original 6 contract classes are kept verbatim:
1. exact cross-module report text       -> test_cross_module_contract_exact_text
2. report really consumes top_words     -> test_report_matches_top_words_direct_call
3. empty / separator-only / digit-only  -> test_empty_and_all_separator_text
4. non-positive n                       -> test_nonpositive_n_returns_header_only
5. tie-breaking                         -> test_ties_break_alphabetically
6. casefold merging                     -> test_casefold_merges_mixed_case_counts
7. digits/punct split + determinism     -> test_digits_punctuation_split_and_determinism

Second-pass boundary classes added on top (>= 9 tests total):
8. Unicode mixed-script separators      -> test_unicode_mixed_script_act_as_separators
9. huge n capped by vocabulary          -> test_huge_n_is_capped_by_vocabulary_size
10. very long text + determinism        -> test_very_long_text_streams_and_stays_deterministic
11. falsy text (None / "") gracefulness -> test_falsy_text_returns_empty_ranking_or_header
12. truthy non-str text -> TypeError    -> test_truthy_non_str_text_raises_typeerror
13. non-integer n -> TypeError          -> test_non_integer_n_raises_typeerror
"""

from report import build_report
from wordfreq import top_words

HEADER = "TOP-WORDS"


def _assert_raises(exc_type, call, *args):
    """Minimal pytest-free helper: assert ``call(*args)`` raises exc_type."""
    try:
        call(*args)
    except exc_type:
        return
    raise AssertionError(f"{exc_type.__name__} was not raised by {call.__name__}{args!r}")


def test_cross_module_contract_exact_text():
    """Full build_report output asserted character by character."""
    text = "The quick brown fox jumps over the lazy dog. The dog barks!"
    expected = "\n".join([
        HEADER,
        "the: 3",
        "dog: 2",
        "barks: 1",
        "brown: 1",
        "fox: 1",
    ])
    assert build_report(text, 5) == expected


def test_report_matches_top_words_direct_call():
    """Report lines must equal a direct top_words call: proof that the
    downstream module really consumes the upstream API result."""
    text = "alpha beta alpha gamma beta alpha delta"
    words = top_words(text, 3)
    expected = "\n".join([HEADER] + [f"{word}: {count}" for word, count in words])
    assert build_report(text, 3) == expected


def test_empty_and_all_separator_text():
    """Empty or separator-only input -> only the fixed header."""
    assert build_report("") == HEADER
    assert build_report("!!! ??? ... --- ,,, ;;;") == HEADER
    assert build_report("42 17 3.14 100%") == HEADER


def test_nonpositive_n_returns_header_only():
    text = "hello world hello"
    assert build_report(text, 0) == HEADER
    assert build_report(text, -3) == HEADER
    assert top_words(text, 0) == []


def test_ties_break_alphabetically():
    """Equal counts must come out in ascending word order."""
    text = "zebra apple mango apple zebra mango banana"
    assert top_words(text, 3) == [("apple", 2), ("mango", 2), ("zebra", 2)]
    expected = "\n".join([HEADER, "apple: 2", "mango: 2", "zebra: 2"])
    assert build_report(text, 3) == expected


def test_casefold_merges_mixed_case_counts():
    text = "MixedCase mixedcase MIXEDCASE mixedcase MiXeDcAsE"
    assert top_words(text, 1) == [("mixedcase", 5)]
    assert build_report(text, 1) == HEADER + "\nmixedcase: 5"
    assert "MixedCase" not in build_report(text, 1)


def test_digits_punctuation_split_and_determinism():
    """Digits/punctuation split words; repeated calls are deterministic."""
    text = "it's 42x don't stop42now A_B"
    assert top_words(text, 20) == [
        ("a", 1), ("b", 1), ("don", 1), ("it", 1),
        ("now", 1), ("s", 1), ("stop", 1), ("t", 1), ("x", 1),
    ]
    first = build_report(text, 20)
    second = build_report(text, 20)
    assert first == second
    assert first.endswith("x: 1")
    assert not first.endswith("\n")


def test_unicode_mixed_script_act_as_separators():
    """Non-ASCII letters never crash the counter; they act as separators."""
    text = "café naïve CAFÉ naïve"
    assert top_words(text, 5) == [("caf", 2), ("na", 2), ("ve", 2)]
    expected = "\n".join([HEADER, "caf: 2", "na: 2", "ve: 2"])
    assert build_report(text, 5) == expected


def test_huge_n_is_capped_by_vocabulary_size():
    """``n`` far beyond the vocabulary simply returns every ranked word."""
    text = "b a b a c"
    assert top_words(text, 10**12) == [("a", 2), ("b", 2), ("c", 1)]
    assert top_words(text, 10**12) == top_words(text, 3)
    assert build_report(text, 10**12) == "\n".join([HEADER, "a: 2", "b: 2", "c: 1"])


def test_very_long_text_streams_and_stays_deterministic():
    """A ~300k-token input stays correct, capped and deterministic."""
    text = ("gamma beta alpha " * 100_000).strip()
    assert top_words(text, 2) == [("alpha", 100_000), ("beta", 100_000)]
    first = build_report(text, 2)
    second = build_report(text, 2)
    assert first == second
    assert first.splitlines()[1:] == ["alpha: 100000", "beta: 100000"]


def test_falsy_text_returns_empty_ranking_or_header():
    """None / empty text stay graceful instead of crashing."""
    assert top_words(None, 3) == []
    assert top_words("", 3) == []
    assert build_report(None) == HEADER
    assert build_report("") == HEADER


def test_truthy_non_str_text_raises_typeerror():
    """A truthy non-str ``text`` fails fast with an explicit TypeError."""
    _assert_raises(TypeError, top_words, 12345, 3)
    _assert_raises(TypeError, top_words, b"abc", 3)
    _assert_raises(TypeError, build_report, ["abc"], 3)


def test_non_integer_n_raises_typeerror():
    """A non-integer ``n`` fails fast; a huge int stays valid."""
    _assert_raises(TypeError, top_words, "hello world", "3")
    _assert_raises(TypeError, top_words, "hello world", 2.5)
    assert top_words("hello world hello", 10**18) == [("hello", 2), ("world", 1)]
