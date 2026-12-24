"""跨模块契约测试：wordfreq.top_words 与 report.build_report。

可用 pytest 运行；也可直接 `python test_contract.py` 以普通断言运行（文末 runner）。
"""

from __future__ import annotations

# 包导入优先（qualified：sys.modules 键唯一，避免多 Agent 同名顶层模块在单
# pytest 进程内互相污染）；直接执行本文件（非包上下文）时回退同目录导入。
try:
    from b3_trials.main_advance_lfl_coordinated_r2.agent_b import (
        report as report_module,
        wordfreq,
    )

    build_report = report_module.build_report
except ImportError:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import report as report_module
    from report import build_report
    from wordfreq import top_words


def test_cross_module_contract_exact():
    """契约1：已知输入，build_report 输出逐字符精确断言。"""
    text = "Apple banana apple CHERRY banana apple"
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    result = build_report(text, 5)
    assert result == expected, f"got={result!r} expected={expected!r}"


def test_report_matches_direct_top_words():
    """契约2：report 输出与直接调用 top_words 构造的文本逐行一致。"""
    text = "one Two three two ONE four"
    words = top_words(text, 2)
    expected = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in words])
    assert build_report(text, 2) == expected
    # 独立核对排序事实：one/two 并列 2 次，按字母序 one 在前
    assert words == [("one", 2), ("two", 2)]
    assert build_report(text, 2) == "TOP-WORDS\none: 2\ntwo: 2"


def test_report_really_delegates_to_upstream():
    """契约2补强：注入 spy 证明 build_report 真实调用其绑定的上游 top_words。"""
    calls: list[tuple[str, int]] = []

    def spy(text: str, n: int) -> list[tuple[str, int]]:
        calls.append((text, n))
        return [("zz", 1)]

    original = report_module.top_words
    report_module.top_words = spy
    try:
        out = report_module.build_report("ignored", 7)
    finally:
        report_module.top_words = original

    assert calls == [("ignored", 7)]
    assert out == "TOP-WORDS\nzz: 1"


def test_empty_or_all_separators():
    """契约3：空文本/全标点/纯数字 → 仅 TOP-WORDS，且不以换行结尾。"""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ... ??? ,,, ;;;") == "TOP-WORDS"
    assert build_report("123 456\t789") == "TOP-WORDS"
    assert not build_report("!!!").endswith("\n")


def test_non_positive_n():
    """契约4：n<=0 → 仅 TOP-WORDS；上游直接调用同样返回 []。"""
    text = "alpha beta alpha"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"
    assert top_words(text, 0) == []
    assert top_words(text, -1) == []


def test_tie_breaks_alphabetically():
    """契约5：并列频次按字母序升序。"""
    text = "banana apple cherry banana apple cherry"
    assert top_words(text, 3) == [("apple", 2), ("banana", 2), ("cherry", 2)]
    assert build_report(text, 3) == "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 2"


def test_casefold_merges_counts():
    """契约6：大小写折叠合并计数，返回小写。"""
    text = "Hello HELLO hello HeLLo world"
    assert top_words(text, 5) == [("hello", 4), ("world", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nhello: 4\nworld: 1"


def test_digits_and_symbols_are_separators():
    """边界：数字/符号不并入词，仅作分隔符。"""
    text = "abc123abc...abc!def"
    assert top_words(text, 5) == [("abc", 3), ("def", 1)]
    assert build_report(text, 5) == "TOP-WORDS\nabc: 3\ndef: 1"


def test_n_truncates_result():
    """边界：n 截断结果长度；n 超过词数时返回全部。"""
    text = "b a b a c b"
    assert top_words(text, 2) == [("b", 3), ("a", 2)]
    assert top_words(text, 10) == [("b", 3), ("a", 2), ("c", 1)]
    assert build_report(text, 2) == "TOP-WORDS\nb: 3\na: 2"


if __name__ == "__main__":
    _tests = [
        test_cross_module_contract_exact,
        test_report_matches_direct_top_words,
        test_report_really_delegates_to_upstream,
        test_empty_or_all_separators,
        test_non_positive_n,
        test_tie_breaks_alphabetically,
        test_casefold_merges_counts,
        test_digits_and_symbols_are_separators,
        test_n_truncates_result,
    ]
    for _t in _tests:
        _t()
        print(f"PASS {_t.__name__}")
    print(f"ALL {len(_tests)} TESTS PASSED")
