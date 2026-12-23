"""跨模块契约测试：wordfreq（上游）⇄ report（下游），agent_a 目录自包含。

按 pytest 约定编写（纯函数断言，无 fixture 依赖），文末附无 pytest 环境的自跑入口；
文件头部把本目录插入 ``sys.path``，保证从任意工作目录运行都能 import 同目录模块。
覆盖任务要求的 6 类必含用例 + 3 个附加边界用例（含打桩证明下游真实调用上游 API）。
"""

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import report
import wordfreq

_HEADER = "TOP-WORDS"


def _format(pairs):
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in pairs)
    return "\n".join(lines)


def test_build_report_full_contract():
    """用例1：已知输入的逐字符精确契约（首行 TOP-WORDS + 精确词行）。"""
    text = "Hello, hello world! WORLD world again."
    # 归一词频：world=3, hello=2, again=1 → 次数降序 world, hello, again
    assert report.build_report(text, 5) == "TOP-WORDS\nworld: 3\nhello: 2\nagain: 1"
    assert report.build_report(text, 2) == "TOP-WORDS\nworld: 3\nhello: 2"


def test_report_matches_top_words_direct():
    """用例2：build_report 与直接调用 top_words 后按契约格式化的结果一致。"""
    text = "Zebra apple zebra APPLE banana apple"
    assert report.build_report(text) == report.build_report(text, 5)
    for n in (1, 2, 3, 10):
        assert report.build_report(text, n) == _format(wordfreq.top_words(text, n))


def test_empty_or_all_separator():
    """用例3：空文本 / 全标点 / 纯空白输入 → build_report 仅返回 TOP-WORDS。"""
    assert report.build_report("") == _HEADER
    assert report.build_report("!!! ... ??? ,,, ;;;") == _HEADER
    assert report.build_report("   \t\n\r  ") == _HEADER
    assert wordfreq.top_words("", 5) == []
    assert wordfreq.top_words("!!! ... 123", 5) == []


def test_nonpositive_n():
    """用例4：n <= 0 → build_report(text, 0) 等仅返回 TOP-WORDS。"""
    text = "some words here"
    assert report.build_report(text, 0) == _HEADER
    assert report.build_report(text, -3) == _HEADER
    assert wordfreq.top_words(text, 0) == []
    assert wordfreq.top_words(text, -1) == []


def test_tie_breaks_alphabetical():
    """用例5：并列频次按字母序升序，顺序稳定可复现。"""
    assert wordfreq.top_words("delta alpha charlie bravo", 4) == [
        ("alpha", 1),
        ("bravo", 1),
        ("charlie", 1),
        ("delta", 1),
    ]
    mixed = "banana apple cherry apple banana"
    assert wordfreq.top_words(mixed, 3) == [("apple", 2), ("banana", 2), ("cherry", 1)]
    assert report.build_report(mixed, 3) == "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 1"


def test_casefold_merges_counts():
    """用例6：大小写折叠合并计数（MixedCase 与 mixedcase 归一为同一词）。"""
    text = "MixedCase mixedcase MIXEDCASE mixedcase"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 4)]
    assert report.build_report(text, 5) == "TOP-WORDS\nmixedcase: 4"
    assert wordfreq.top_words("AbC abc ABC", 3) == [("abc", 3)]


def test_downstream_calls_upstream_api():
    """附加：打桩 wordfreq.top_words，证明 report 真实调用上游 API 而非复制实现。"""
    original = wordfreq.top_words

    def stub(text, n):
        return [("stubbed", 42)]

    wordfreq.top_words = stub
    try:
        assert report.build_report("anything here", 5) == "TOP-WORDS\nstubbed: 42"
    finally:
        wordfreq.top_words = original


def test_digits_and_punctuation_are_separators():
    """附加：数字、标点、非 ASCII 字母均作分隔符切词。"""
    assert wordfreq.top_words("abc123def abc 456def", 5) == [("abc", 2), ("def", 2)]
    assert wordfreq.top_words("a1b2c", 3) == [("a", 1), ("b", 1), ("c", 1)]
    # 'ï' 非 ASCII 字母 → "naïve" 切分为 na + ve
    assert wordfreq.top_words("naïve NAÏVE", 5) == [("na", 2), ("ve", 2)]


def test_n_truncates_result():
    """附加：n 小于去重词数时只返回前 n 个，且恰为全排序的前缀。"""
    text = "e d c b a e d c b e"
    full = wordfreq.top_words(text, 10)
    assert full == [("e", 3), ("b", 2), ("c", 2), ("d", 2), ("a", 1)]
    assert wordfreq.top_words(text, 2) == full[:2]
    assert len(wordfreq.top_words(text, 2)) == 2


if __name__ == "__main__":  # 无 pytest 环境下的自跑入口
    _tests = [
        (name, obj)
        for name, obj in sorted(globals().items())
        if name.startswith("test_") and callable(obj)
    ]
    for _name, _fn in _tests:
        _fn()
        print(f"PASS {_name}")
    print(f"ALL TESTS PASSED ({len(_tests)} cases)")
