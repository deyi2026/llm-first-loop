"""跨模块契约测试：report（下游）<-> wordfreq（上游）。

仅依赖本目录两模块；函数以裸 assert 表达断言，pytest 可直接收集。
"""

from __future__ import annotations

from report import build_report
from wordfreq import top_words

# 用例1固定输入：the:3, cat:2, and/hat/sat 各:1 -> top3 = the, cat, and
KNOWN_TEXT = "The cat and the hat. The cat sat!"
KNOWN_N = 3
KNOWN_EXPECTED = "TOP-WORDS\nthe: 3\ncat: 2\nand: 1"


def test_build_report_exact_contract():
    """用例1 跨模块契约：首行 TOP-WORDS + 精确词行，逐字符断言。"""
    assert build_report(KNOWN_TEXT, KNOWN_N) == KNOWN_EXPECTED


def test_report_matches_top_words_direct_call():
    """用例2 一致性：build_report 输出与直接调用 top_words 构造结果完全一致。"""
    cases = [
        ("alpha beta alpha gamma beta alpha delta", 4),
        ("B b A a B", 2),
        ("one1two2three, four-four one", 10),
    ]
    for text, n in cases:
        expected = "\n".join(
            ["TOP-WORDS"] + [f"{word}: {count}" for word, count in top_words(text, n)]
        )
        assert build_report(text, n) == expected


def test_empty_and_all_punctuation_inputs():
    """用例3 空文本/全分隔符输入：build_report == "TOP-WORDS"。"""
    assert build_report("", 5) == "TOP-WORDS"
    assert build_report("!!! ??? ,,, ;;; --- ...", 5) == "TOP-WORDS"
    assert build_report("123 456\t789\n", 5) == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    """用例4 n<=0：build_report(text, 0) == "TOP-WORDS"；上游直接返回空列表。"""
    text = "hello world hello"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []


def test_tie_breaks_alphabetically():
    """用例5 并列频次按字母序升序，顺序稳定。"""
    text = "zebra apple mango zebra apple mango"
    assert top_words(text, 3) == [("apple", 2), ("mango", 2), ("zebra", 2)]
    assert build_report(text, 3) == "TOP-WORDS\napple: 2\nmango: 2\nzebra: 2"


def test_casefold_merges_counts():
    """用例6 大小写折叠：MixedCase 与 mixedcase 计数合并为小写。"""
    text = "MixedCase mixedcase MIXEDCASE"
    assert top_words(text, 5) == [("mixedcase", 3)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 3"


def test_digits_and_punctuation_split_words():
    """补充边界：数字/标点为分隔符，abc123def 拆为 abc 与 def 两词。"""
    text = "abc123def, ghi-jkl abc abc"
    assert top_words(text, 5) == [("abc", 3), ("def", 1), ("ghi", 1), ("jkl", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nabc: 3\ndef: 1\nghi: 1\njkl: 1"


def test_determinism_same_input_same_output():
    """补充边界：确定性——同输入重复调用输出完全一致。"""
    text = "delta charlie bravo delta alpha bravo delta"
    first = build_report(text, 2)
    for _ in range(3):
        assert build_report(text, 2) == first
    assert first == "TOP-WORDS\ndelta: 3\nbravo: 2"
