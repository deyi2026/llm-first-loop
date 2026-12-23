"""test_contract — Agent B 跨模块契约测试（wordfreq <-> report）。

覆盖 6 类必需用例 + 2 个补充：跨模块精确契约、上下游一致性（真实调用
证明）、空/全分隔符输入、n<=0、并列频次字母序、大小写折叠合并、
默认 n=5、确定性输出（无结尾换行）。
运行方式：由父会话执行 pytest（本 Agent 不跑 pytest）。
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import report as report_module
import wordfreq as wordfreq_module
from report import build_report
from wordfreq import top_words


def test_cross_module_contract_exact_text():
    """契约1：已知输入 -> 首行 TOP-WORDS + 精确词行（逐字符断言）。"""
    text = "Hello, world! Hello... APPLE apple"
    # 词频：hello=2, apple=2（并列按字母序 apple 在前）, world=1
    expected = "TOP-WORDS\napple: 2\nhello: 2\nworld: 1"
    assert build_report(text) == expected

    # 数字是分隔符：abc123def 是两个词
    assert build_report("abc123def") == "TOP-WORDS\nabc: 1\ndef: 1"
    assert top_words("abc123def", 10) == [("abc", 1), ("def", 1)]


def test_report_consistent_with_top_words_direct_call():
    """契约2：build_report 输出与直接调用 top_words 的结果完全一致。"""
    text = "Zebra apple Zebra banana apple cherry zebra ZEBRA"
    n = 3
    direct = top_words(text, n)
    body = "\n".join(f"{word}: {count}" for word, count in direct)
    assert build_report(text, n) == "TOP-WORDS\n" + body
    # 行数 = 词数 + 标题行
    assert len(build_report(text, n).splitlines()) == len(direct) + 1


def test_report_really_imports_wordfreq_api():
    """契约2补强：report 模块绑定的 top_words 与 wordfreq 模块是同一函数对象，
    证明下游真实 import 了上游 API（而非重复实现）。"""
    assert report_module.top_words is wordfreq_module.top_words


def test_empty_and_all_separator_inputs():
    """契约3：空文本/全标点/纯空白 -> 仅返回标题行；top_words 返回空列表。"""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ,,, ;;; ??? ...") == "TOP-WORDS"
    assert build_report(" \t\n\r  ") == "TOP-WORDS"
    assert top_words("", 5) == []
    assert top_words("!!! 123 --- ...", 5) == []
    assert build_report("") == "\n".join(["TOP-WORDS"])  # 无结尾换行


def test_non_positive_n_returns_empty():
    """契约4：n<=0 -> build_report 仅标题；top_words 空列表。"""
    text = "apple banana apple"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_tie_frequency_sorted_alphabetically():
    """契约5：并列频次按字母序升序，截断取并列前缀，顺序稳定可复现。"""
    text = "pear banana orange apple pear banana orange apple"
    # 每词恰出现 2 次，全部并列
    assert top_words(text, 4) == [
        ("apple", 2),
        ("banana", 2),
        ("orange", 2),
        ("pear", 2),
    ]
    # n 截断取并列前缀（非随机子集）
    assert top_words(text, 2) == [("apple", 2), ("banana", 2)]
    assert build_report(text, 4) == (
        "TOP-WORDS\napple: 2\nbanana: 2\norange: 2\npear: 2"
    )
    # 多次调用结果一致（并列顺序确定性）
    assert top_words(text, 4) == top_words(text, 4)


def test_casefold_merges_counts():
    """契约6：大小写折叠——MixedCase/mixedcase/MIXEDCASE 计数合并且返回小写。"""
    text = "MixedCase mixedcase MIXEDCASE Mixedcase"
    assert top_words(text, 5) == [("mixedcase", 4)]
    assert build_report(text) == "TOP-WORDS\nmixedcase: 4"


def test_default_n_is_five_and_deterministic():
    """补充：默认 n=5；同输入同输出；不以换行结尾。"""
    text = "one two three four five six seven"
    out = build_report(text)  # 默认 n=5
    assert out == "TOP-WORDS\nfive: 1\nfour: 1\none: 1\nseven: 1\nsix: 1"
    assert len(out.splitlines()) == 6  # 标题 + 5 个词
    assert build_report(text) == build_report(text)
    assert not out.endswith("\n")
