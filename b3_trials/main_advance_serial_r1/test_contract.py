"""Contract tests for wordfreq.top_words (upstream) and report.build_report (downstream).

Runnable with pytest, or standalone without pytest:
    python test_contract.py
(the ``__main__`` runner below executes every test function directly).
"""

from wordfreq import top_words
from report import build_report


def test_cross_module_contract_exact_text():
    """Requirement 1: exact, character-by-character cross-module contract."""
    text = "Hello world hello"
    assert build_report(text, 5) == "TOP-WORDS\nhello: 2\nworld: 1"


def test_report_matches_top_words_direct_call():
    """Requirement 2: downstream output must equal a report rebuilt from a
    direct call to the upstream API — the contract proof that report.py
    really calls wordfreq.top_words."""
    text = "the quick brown fox the fox lazy dog"
    n = 3
    rebuilt = "\n".join(
        ["TOP-WORDS"] + [f"{word}: {count}" for word, count in top_words(text, n)]
    )
    assert build_report(text, n) == rebuilt
    # Anchor the upstream API itself: count-desc, then alphabetical tie order.
    assert top_words(text, n)[:2] == [("fox", 2), ("the", 2)]


def test_empty_and_all_punctuation_text():
    """Requirement 3: empty text and all-separator text report only the header."""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ... ??? ;;;") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    """Requirement 4: n <= 0 yields the header only."""
    text = "alpha beta alpha"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"


def test_tied_counts_sorted_alphabetically():
    """Requirement 5: equal counts are ordered alphabetically, stably."""
    text = "delta alpha charlie delta alpha charlie"
    expected = "TOP-WORDS\nalpha: 2\ncharlie: 2\ndelta: 2"
    assert build_report(text, 3) == expected


def test_case_folding_merges_counts():
    """Requirement 6: case variants merge into one lowercase word."""
    text = "MixedCase mixedcase MIXEDCASE"
    expected = "TOP-WORDS\nmixedcase: 3"
    assert build_report(text, 5) == expected


def test_digits_and_punctuation_are_separators():
    """Edge: digits/punctuation split runs; only ASCII letters form words."""
    text = "abc123abc 456abc"
    expected = "TOP-WORDS\nabc: 3"
    assert build_report(text, 5) == expected


def test_n_truncates_ranked_list():
    """Edge: n truncates the ranked list after sorting."""
    text = "b b b a a c"
    expected = "TOP-WORDS\nb: 3\na: 2"
    assert build_report(text, 2) == expected


if __name__ == "__main__":
    _tests = [
        test_cross_module_contract_exact_text,
        test_report_matches_top_words_direct_call,
        test_empty_and_all_punctuation_text,
        test_non_positive_n_returns_header_only,
        test_tied_counts_sorted_alphabetically,
        test_case_folding_merges_counts,
        test_digits_and_punctuation_are_separators,
        test_n_truncates_ranked_list,
    ]
    for _t in _tests:
        _t()
        print(f"PASS {_t.__name__}")
    print(f"ALL {len(_tests)} TESTS PASSED")
