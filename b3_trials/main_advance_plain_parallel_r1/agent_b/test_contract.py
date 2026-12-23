"""跨模块契约测试：wordfreq.top_words 与 report.build_report（Agent B，>=6 用例）。

导入前提：本目录与 b3_trials/ 链均含 __init__.py（2026-12-24 collection
isolation 修复），pytest 按包路径导入测试模块，跨模块导入使用完整包路径，
避免两个 agent 目录的同名顶层模块在 sys.modules 中互相覆盖。
"""

from __future__ import annotations

from b3_trials.main_advance_plain_parallel_r1.agent_b.report import build_report
from b3_trials.main_advance_plain_parallel_r1.agent_b.wordfreq import top_words


def test_build_report_exact_text_contract():
    """契约1：跨模块契约——已知输入完整文本逐字符精确断言。"""
    text = "apple banana apple cherry banana apple"
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    assert build_report(text, 3) == expected


def test_report_consistent_with_top_words():
    """契约2：report 输出与直接调用 top_words 的结果一致。"""
    text = "alpha beta alpha gamma beta alpha delta gamma"
    direct = top_words(text, 4)
    expected = "TOP-WORDS\n" + "\n".join(f"{w}: {c}" for w, c in direct)
    assert build_report(text, 4) == expected
    assert direct == [
        ("alpha", 3),
        ("beta", 2),
        ("gamma", 2),
        ("delta", 1),
    ]


def test_empty_and_punctuation_only():
    """契约3：空文本 / 全分隔符（标点、数字、空白）输入。"""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ;;; 123 --- ...") == "TOP-WORDS"
    assert top_words("!!! 123", 5) == []


def test_non_positive_n():
    """契约4：n <= 0 时仅返回表头。"""
    assert build_report("hello world hello", 0) == "TOP-WORDS"
    assert build_report("hello world hello", -3) == "TOP-WORDS"
    assert top_words("hello world hello", -1) == []


def test_tie_break_alphabetical():
    """契约5：同频词按字母序升序（顺序稳定）。"""
    text = "banana cherry apple banana cherry apple"
    assert top_words(text, 3) == [("apple", 2), ("banana", 2), ("cherry", 2)]
    assert build_report(text, 10) == "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 2"


def test_casefold_merges_counts():
    """契约6：大小写折叠——MixedCase 与 mixedcase 计数合并，返回小写。"""
    text = "MixedCase mixedcase MIXEDCASE plain"
    assert top_words(text, 10) == [("mixedcase", 3), ("plain", 1)]
    assert build_report(text, 10) == "TOP-WORDS\nmixedcase: 3\nplain: 1"


def test_non_ascii_and_digits_are_separators():
    """补充边界：非 ASCII 字母与数字均为分隔符。"""
    assert top_words("abc123abc!!abc 456", 10) == [("abc", 3)]
    # ï 非 ASCII 字母：naïve 被切成 na + ve 两段
    assert top_words("naïve", 10) == [("na", 1), ("ve", 1)]
    assert build_report("abc123abc!!abc 456", 1) == "TOP-WORDS\nabc: 3"


def test_deterministic_and_no_trailing_newline():
    """补充边界：确定性输出且不以换行结尾。"""
    text = "dog cat dog"
    first = build_report(text, 2)
    assert first == build_report(text, 2)
    assert first == "TOP-WORDS\ndog: 2\ncat: 1"
    assert not first.endswith("\n")


def test_default_n_is_five():
    """补充边界：build_report 默认 n=5。"""
    text = "a b c d e f a b c d e a b c d a b c a b a"
    expected = "TOP-WORDS\na: 6\nb: 5\nc: 4\nd: 3\ne: 2"
    assert build_report(text) == expected
    assert build_report(text) == build_report(text, 5)
