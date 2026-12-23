"""跨模块契约测试: wordfreq.top_words <-> report.build_report。

可用 pytest 运行, 也可直接 `python test_contract.py`(内置 runner, 非 pytest)。
"""

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import wordfreq
import report


def test_build_report_exact_text():
    """契约1: 已知输入, 含 TOP-WORDS 首行与精确词行的逐字符断言。"""
    text = "Alpha beta ALPHA gamma beta alpha delta!"
    expected = (
        "TOP-WORDS\n"
        "alpha: 3\n"
        "beta: 2\n"
        "delta: 1\n"
        "gamma: 1"
    )
    actual = report.build_report(text)
    assert actual == expected
    assert len(actual) == len(expected)
    for i, (a, e) in enumerate(zip(actual, expected)):
        assert a == e, f"位置 {i}: {a!r} != {e!r}"
    assert not actual.endswith("\n")


def test_report_consistent_with_top_words():
    """契约2: report 与 top_words 直接调用结果一致(下游真实调用上游 API 的证明)。"""
    assert report.top_words is wordfreq.top_words
    cases = [
        ("Hello world hello; WORLD, apple! 123 banana apple banana", 5),
        ("one two three one three", 2),
        ("a a b b c", 10),
        ("", 3),
        ("!!! ... ???", 4),
    ]
    for text, n in cases:
        direct = wordfreq.top_words(text, n)
        rebuilt = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in direct])
        assert report.build_report(text, n) == rebuilt


def test_empty_and_punctuation_only():
    """契约3: 空文本/全标点输入, build_report == "TOP-WORDS"。"""
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("!!! ,,, ... ;;; ---") == "TOP-WORDS"
    assert wordfreq.top_words("", 5) == []
    assert wordfreq.top_words("!!! ,,, ...", 5) == []


def test_non_positive_n():
    """契约4: n<=0 时 build_report(text, 0) == "TOP-WORDS"。"""
    text = "hello world hello"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -3) == "TOP-WORDS"
    assert wordfreq.top_words(text, 0) == []
    assert wordfreq.top_words(text, -1) == []


def test_tie_break_alphabetical():
    """契约5: 同频词按字母序升序, 顺序稳定。"""
    text = "zeta zeta beta beta mu mu"
    assert wordfreq.top_words(text, 10) == [("beta", 2), ("mu", 2), ("zeta", 2)]
    assert report.build_report(text, 10) == "TOP-WORDS\nbeta: 2\nmu: 2\nzeta: 2"


def test_casefold_merge():
    """契约6: 大小写折叠, MixedCase 与 mixedcase 计数合并。"""
    text = "MixedCase mixedcase MIXEDCASE MiXeDcAsE"
    assert wordfreq.top_words(text, 3) == [("mixedcase", 4)]
    assert report.build_report(text, 3) == "TOP-WORDS\nmixedcase: 4"


def test_n_truncation():
    """补充: n 截断——多于 n 个词时只返回前 n 个。"""
    text = "delta gamma alpha beta"  # 全部各出现 1 次
    assert wordfreq.top_words(text, 2) == [("alpha", 1), ("beta", 1)]
    assert report.build_report(text, 2) == "TOP-WORDS\nalpha: 1\nbeta: 1"


def test_digits_and_symbols_are_separators():
    """补充: 数字/符号均视为分隔符, 不计入词。"""
    assert wordfreq.top_words("abc123def...ghi", 10) == [
        ("abc", 1),
        ("def", 1),
        ("ghi", 1),
    ]
    assert report.build_report("v2.0 release v2", 10) == "TOP-WORDS\nv: 2\nrelease: 1"


if __name__ == "__main__":
    tests = sorted(name for name in dir() if name.startswith("test_"))
    failures = 0
    for name in tests:
        try:
            globals()[name]()
            print(f"PASS {name}")
        except AssertionError as exc:
            failures += 1
            print(f"FAIL {name}: {exc}")
    print(f"{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
