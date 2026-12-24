"""跨模块契约测试：wordfreq.top_words 与 report.build_report。

全部导入使用完整包路径；由父会话以 pytest 执行（本代理不自跑）。
"""

from __future__ import annotations

from b3_trials.main_advance_plain_parallel_r2.agent_a.report import build_report
from b3_trials.main_advance_plain_parallel_r2.agent_a.wordfreq import top_words


def test_01_cross_module_contract_exact_text():
    """契约1：已知输入下逐字符断言完整报告文本（首行 TOP-WORDS + 精确词行）。"""
    text = "apple banana apple cherry banana apple"
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    assert build_report(text, 3) == expected


def test_02_report_matches_top_words_direct_call():
    """契约2：report 输出与直接调用 top_words 的结果完全一致（下游真实调用上游 API 的证明）。"""
    text = "one two two three three three four"
    report = build_report(text, 2)
    pairs = top_words(text, 2)
    expected = "\n".join(
        ["TOP-WORDS"] + [f"{word}: {count}" for word, count in pairs]
    )
    assert report == expected
    assert pairs == [("three", 3), ("two", 2)]


def test_03_empty_and_separator_only_text():
    """边界3：空文本/全空白/全标点/全数字 => build_report == "TOP-WORDS"。"""
    for text in ["", "   \t\n  ", "!!!???...,", "123 456 789"]:
        assert build_report(text) == "TOP-WORDS"


def test_04_non_positive_n():
    """边界4：n<=0 => build_report(text, n) == "TOP-WORDS"。"""
    text = "alpha beta alpha"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_05_tied_counts_alphabetical_order():
    """边界5：并列频次按字母序升序，顺序稳定。"""
    text = "zebra banana apple delta banana zebra apple"
    # apple=2, banana=2, zebra=2（同频按字母序），delta=1
    assert top_words(text, 4) == [
        ("apple", 2),
        ("banana", 2),
        ("zebra", 2),
        ("delta", 1),
    ]
    expected = "TOP-WORDS\napple: 2\nbanana: 2\nzebra: 2\ndelta: 1"
    assert build_report(text, 4) == expected


def test_06_casefold_merges_counts():
    """边界6：大小写折叠——MixedCase 与 mixedcase 计数合并，返回小写。"""
    text = "MixedCase mixedcase MIXEDCASE mixed MixedCase"
    assert top_words(text, 5) == [("mixedcase", 4), ("mixed", 1)]
    assert "mixedcase: 4" in build_report(text, 5)
    assert "MixedCase" not in build_report(text, 5)


def test_07_n_smaller_than_distinct_words():
    """边界7：n 小于不同词数时截断取前 n；build_report 行数随之截断。"""
    text = "b a b c a b"
    assert top_words(text, 2) == [("b", 3), ("a", 2)]
    assert build_report(text, 2) == "TOP-WORDS\nb: 3\na: 2"
