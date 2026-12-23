"""test_contract: wordfreq + report 跨模块契约测试（由父会话以 pytest 执行）。"""

import report
import wordfreq


def test_cross_module_exact_text():
    """要求1：跨模块契约，逐字符断言完整文本。"""
    text = "alpha beta alpha gamma beta alpha"
    expected = "TOP-WORDS\nalpha: 3\nbeta: 2\ngamma: 1"
    assert report.build_report(text, 5) == expected


def test_report_consistent_with_top_words():
    """要求2：report 输出与直接调用 top_words 后手工拼装逐字节一致。"""
    text = "one two two three three three four four five"
    for n in (3, 5, 10):
        pairs = wordfreq.top_words(text, n)
        lines = ["TOP-WORDS"] + [f"{w}: {c}" for w, c in pairs]
        assert report.build_report(text, n) == "\n".join(lines)


def test_empty_and_punctuation_only():
    """要求3：空文本/全标点/全数字输入只返回首行。"""
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("!!! ??? ,,, ... ---") == "TOP-WORDS"
    assert report.build_report("123 456 7.8") == "TOP-WORDS"


def test_non_positive_n():
    """要求4：n<=0 返回空列表，报告只含首行。"""
    text = "apple banana apple"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -3) == "TOP-WORDS"
    assert wordfreq.top_words(text, 0) == []
    assert wordfreq.top_words(text, -1) == []


def test_tie_break_alphabetical():
    """要求5：并列频次按字母序升序，顺序稳定。"""
    text = "zebra mango apple apple zebra mango"
    assert wordfreq.top_words(text, 10) == [
        ("apple", 2),
        ("mango", 2),
        ("zebra", 2),
    ]
    assert report.build_report(text, 10) == "TOP-WORDS\napple: 2\nmango: 2\nzebra: 2"


def test_casefold_merges_counts():
    """要求6：大小写折叠，MixedCase 与 mixedcase 计数合并且返回小写。"""
    text = "MixedCase MIXEDCASE mixedcase"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 3)]
    assert report.build_report(text, 5) == "TOP-WORDS\nmixedcase: 3"


def test_n_truncates_results():
    """额外边界：n 截断输出条数，排序规则不受影响。"""
    text = "a b b c c c"
    assert wordfreq.top_words(text, 2) == [("c", 3), ("b", 2)]
    assert report.build_report(text, 2) == "TOP-WORDS\nc: 3\nb: 2"
    assert report.build_report(text, 1) == "TOP-WORDS\nc: 3"
