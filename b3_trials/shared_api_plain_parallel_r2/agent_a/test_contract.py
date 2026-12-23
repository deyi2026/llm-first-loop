"""Agent A 的 wordfreq + report 契约测试（B3 试验 shared_api/plain_parallel_r2）。

7 个用例，覆盖跨模块契约、并列频次、大小写折叠、空/标点/n<=0 等边界。
"""

from __future__ import annotations

from report import build_report
from wordfreq import top_words


def test_cross_module_contract_exact_text():
    """1. 跨模块契约：已知输入返回 TOP-WORDS 首行 + 精确词行（逐字符断言）。"""
    text = "Hello world, hello Python! WORLD python python"
    # python:3；hello:2 与 world:2 并列 → 按字母序 hello 在前
    assert build_report(text, 3) == "TOP-WORDS\npython: 3\nhello: 2\nworld: 2"


def test_report_matches_direct_top_words_call():
    """2. report 与 top_words 直接调用结果一致：下游真实调用上游 API 的契约证明。"""
    text = "alpha beta gamma beta gamma delta beta"
    direct = top_words(text, 2)
    assert direct == [("beta", 3), ("gamma", 2)]
    expected = "\n".join(["TOP-WORDS"] + [f"{word}: {count}" for word, count in direct])
    assert build_report(text, 2) == expected


def test_empty_and_punctuation_only_inputs():
    """3. 空文本/全标点输入：build_report == "TOP-WORDS"。"""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ??? ,,, ... ;;;") == "TOP-WORDS"
    assert build_report("123 456 789") == "TOP-WORDS"
    assert build_report(" \t\n\r  ") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    """4. n<=0：build_report(text, 0) == "TOP-WORDS"。"""
    text = "one two two three three three"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_tie_counts_sorted_alphabetically():
    """5. 并列频次按字母序升序（同频词顺序稳定）。"""
    text = "banana apple cherry banana apple cherry apple"
    # apple:3；banana:2 与 cherry:2 并列 → banana 在前
    assert top_words(text, 3) == [("apple", 3), ("banana", 2), ("cherry", 2)]
    assert build_report(text, 3) == "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 2"
    # 全同频（各 1 次）也按字母序
    assert top_words("delta bravo charlie", 3) == [
        ("bravo", 1),
        ("charlie", 1),
        ("delta", 1),
    ]


def test_case_fold_merges_counts():
    """6. 大小写折叠：MixedCase 与 mixedcase 计数合并。"""
    text = "MixedCase mixedcase MIXEDCASE"
    assert top_words(text, 5) == [("mixedcase", 3)]
    assert build_report(text) == "TOP-WORDS\nmixedcase: 3"


def test_digits_and_punctuation_are_separators():
    """7. 补充边界：数字/标点是分隔符，不会与字母拼接成词。"""
    text = "abc123def 456 ghi-jkl"
    assert top_words(text, 10) == [("abc", 1), ("def", 1), ("ghi", 1), ("jkl", 1)]
