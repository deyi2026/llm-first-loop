"""Cross-module contract tests: agent_b.report -> agent_b.wordfreq.

All imports use the full package path (from b3_trials....agent_b....),
mirroring how the parent session executes the suite. Pure pytest-style
functions + asserts; the parent session runs them (this file only declares
the cases).
"""

import b3_trials.main_advance_plain_parallel_r2.agent_b.report as report_module
import b3_trials.main_advance_plain_parallel_r2.agent_b.wordfreq as wordfreq_module
from b3_trials.main_advance_plain_parallel_r2.agent_b.report import build_report
from b3_trials.main_advance_plain_parallel_r2.agent_b.wordfreq import top_words


def test_full_report_exact_characters():
    """Contract case 1: exact full text, character by character."""
    text = "apple banana apple cherry banana apple"
    assert top_words(text, 3) == [("apple", 3), ("banana", 2), ("cherry", 1)]
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    actual = build_report(text, 3)
    assert actual == expected
    assert list(actual) == list(expected)  # explicit char-level assertion
    assert not actual.endswith("\n")


def test_report_agrees_with_direct_top_words_call():
    """Contract case 2: downstream really consumes the upstream API."""
    # Same function object: report imported top_words from wordfreq for real.
    assert report_module.top_words is wordfreq_module.top_words
    samples = [
        ("The cat AND the dog saw the cat. Cat!", 3),
        ("one two two three three three", 2),
        ("Alpha, beta; alpha! beta? alpha", 5),
    ]
    for text, n in samples:
        lines = ["TOP-WORDS"]
        lines.extend(f"{word}: {count}" for word, count in top_words(text, n))
        expected = "\n".join(lines)
        assert build_report(text, n) == expected


def test_empty_and_separator_only_text():
    """Contract case 3: empty / punctuation-only / digit-only inputs."""
    assert build_report("", 5) == "TOP-WORDS"
    assert build_report("!!! ,,, ... ;;", 5) == "TOP-WORDS"
    assert build_report("123 456-789", 5) == "TOP-WORDS"
    assert top_words("", 5) == []
    assert top_words("!!! ,,, ...", 5) == []
    assert top_words("123 456", 5) == []


def test_non_positive_n():
    """Contract case 4: n <= 0 yields the header-only report."""
    text = "apple banana apple"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -3) == []


def test_tie_break_is_alphabetical():
    """Contract case 5: equal frequencies sorted alphabetically ascending."""
    text = "banana apple cherry date"
    assert top_words(text, 4) == [
        ("apple", 1),
        ("banana", 1),
        ("cherry", 1),
        ("date", 1),
    ]
    assert top_words(text, 2) == [("apple", 1), ("banana", 1)]
    expected = "TOP-WORDS\napple: 1\nbanana: 1\ncherry: 1\ndate: 1"
    assert build_report(text, 4) == expected


def test_casefold_merges_counts():
    """Contract case 6: MixedCase / mixedcase / MIXEDCASE merge into one."""
    text = "MixedCase mixedcase MIXEDCASE MixedCase other"
    assert top_words(text, 5) == [("mixedcase", 4), ("other", 1)]
    expected = "TOP-WORDS\nmixedcase: 4\nother: 1"
    assert build_report(text, 5) == expected
    # Default parameter n=5 behaves exactly like the explicit call.
    assert build_report(text) == expected


def test_digits_and_punctuation_split_words():
    """Boundary: digits/punctuation terminate words; output is lowercase."""
    text = "abc123def ... Hello,WORLD: hello"
    assert top_words(text, 5) == [
        ("hello", 2),
        ("abc", 1),
        ("def", 1),
        ("world", 1),
    ]
