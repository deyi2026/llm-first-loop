"""跨模块契约测试：下游 report 真实依赖上游 wordfreq。

运行前提：pytest 以 agent_b 目录插入 sys.path（无 __init__.py 的测试根布局），
使 `import report` / `import wordfreq` 解析到本目录的真实模块。
"""

from report import build_report
from wordfreq import top_words


def test_01_cross_module_contract_exact_text():
    """契约1：已知输入下 build_report 的完整文本逐字符断言。"""
    text = "The quick brown fox jumps over the lazy dog. The dog barks!"
    # 词频：the=3, dog=2, barks/brown/fox/jumps/lazy/over/quick 各=1
    # 同频按字母序升序。
    expected = "\n".join([
        "TOP-WORDS",
        "the: 3",
        "dog: 2",
        "barks: 1",
        "brown: 1",
        "fox: 1",
        "jumps: 1",
        "lazy: 1",
        "over: 1",
        "quick: 1",
    ])
    assert build_report(text, 9) == expected


def test_02_report_matches_top_words_direct_call():
    """契约2：report 输出与直接调用 top_words 的结果一致（下游真实调用上游的证明）。"""
    text = "Alpha beta alpha gamma beta alpha delta epsilon"
    n = 3
    words = top_words(text, n)
    expected = "\n".join(["TOP-WORDS"] + [f"{word}: {count}" for word, count in words])
    assert build_report(text, n) == expected
    # 同时验证派生值本身符合规格，防止两侧一起错：
    assert words == [("alpha", 3), ("beta", 2), ("delta", 1)]


def test_03_empty_text_and_punctuation_only():
    """边界：空文本与全标点/数字输入返回仅首行。"""
    assert build_report("") == "TOP-WORDS"
    assert build_report("!!! ??? ... ,,, ---") == "TOP-WORDS"
    assert build_report("123 42 7") == "TOP-WORDS"


def test_04_non_positive_n_returns_header_only():
    """边界：n<=0 返回仅首行。"""
    text = "one two two three three three"
    assert build_report(text, 0) == "TOP-WORDS"
    assert build_report(text, -3) == "TOP-WORDS"


def test_05_tie_breaks_alphabetical():
    """同频并列按字母序升序（顺序稳定）。"""
    text = "zebra apple mango apple zebra mango apple mango zebra"
    assert top_words(text, 3) == [("apple", 3), ("mango", 3), ("zebra", 3)]
    assert build_report(text, 3) == "TOP-WORDS\napple: 3\nmango: 3\nzebra: 3"


def test_06_casefold_merges_counts():
    """大小写折叠：MixedCase 与 mixedcase 计数合并。"""
    text = "MixedCase mixedcase MIXEDCASE MixedCase"
    assert top_words(text, 5) == [("mixedcase", 4)]
    assert build_report(text, 5) == "TOP-WORDS\nmixedcase: 4"


def test_07_digits_and_punctuation_are_separators():
    """分隔符：数字/标点/连字符均切断词。"""
    text = "abc123def, ghi-jkl... abc!def"
    assert top_words(text, 10) == [("abc", 2), ("def", 2), ("ghi", 1), ("jkl", 1)]
    assert build_report(text, 2) == "TOP-WORDS\nabc: 2\ndef: 2"
