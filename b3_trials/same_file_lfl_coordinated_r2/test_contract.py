"""test_contract -- 跨模块契约测试：report.py 真实调用 wordfreq.top_words。

纯 assert 断言、零第三方依赖：可由 pytest 收集运行，也可直接
``python test_contract.py`` 经 __main__ 入口独立执行。
"""

import wordfreq
import report


def test_cross_module_contract_exact_text():
    """需求1 跨模块契约：已知输入的完整文本逐字符断言（整串相等即逐字符相等）。"""
    text = "Hello world! Hello PYTHON; hello? world world"
    out = report.build_report(text, 3)
    # hello:3 与 world:3 并列 -> 字母序 hello 在前；python:1 次之
    assert out == "TOP-WORDS\nhello: 3\nworld: 3\npython: 1"


def test_report_matches_direct_top_words_call():
    """需求2 一致性：build_report 输出 == 上游 top_words 直接调用结果的同构渲染。"""
    text = "alpha beta alpha gamma beta alpha delta"
    direct = wordfreq.top_words(text, 4)
    expected = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in direct])
    assert report.build_report(text, 4) == expected


def test_report_really_calls_wordfreq_top_words():
    """需求2 增强：spy 探针证明 build_report 真实调用了 wordfreq.top_words API。"""
    original = wordfreq.top_words
    calls: list[tuple[str, int]] = []

    def spy(text, n):
        calls.append((text, n))
        return original(text, n)

    wordfreq.top_words = spy
    try:
        out = report.build_report("b a b", 2)
    finally:
        wordfreq.top_words = original

    assert calls == [("b a b", 2)]
    assert out == "TOP-WORDS\nb: 2\na: 1"


def test_empty_and_punctuation_only():
    """需求3 边界：空文本/全空白/全标点/纯数字（数字为分隔符）-> 仅首行。"""
    assert report.build_report("") == "TOP-WORDS"
    assert report.build_report("   \t\n  ") == "TOP-WORDS"
    assert report.build_report("!!! ??? ,,, ... ;;;") == "TOP-WORDS"
    assert report.build_report("123 456 789") == "TOP-WORDS"


def test_non_positive_n_returns_header_only():
    """需求4 边界：n <= 0 -> 仅返回首行。"""
    text = "a b c a"
    assert report.build_report(text, 0) == "TOP-WORDS"
    assert report.build_report(text, -3) == "TOP-WORDS"


def test_ties_sorted_alphabetically():
    """需求5 并列频次：三词同频 -> 按字母序升序，输出顺序确定。"""
    text = "pear apple pear apple mango mango"
    assert wordfreq.top_words(text, 5) == [("apple", 2), ("mango", 2), ("pear", 2)]
    assert report.build_report(text, 5) == "TOP-WORDS\napple: 2\nmango: 2\npear: 2"


def test_casefold_merges_counts():
    """需求6 大小写折叠：MixedCase 与 mixedcase 等变体计数合并、返回小写。"""
    text = "MixedCase mixedcase MIXEDCASE MiXeDcAsE"
    assert wordfreq.top_words(text, 10) == [("mixedcase", 4)]
    assert report.build_report(text, 5) == "TOP-WORDS\nmixedcase: 4"


def test_digits_are_separators():
    """补充边界：数字是分隔符，不产生含数字词。"""
    assert wordfreq.top_words("abc123def ABC456def", 10) == [("abc", 2), ("def", 2)]


def test_n_larger_than_distinct_words():
    """补充边界：n 超过去重词数时安全返回全部词。"""
    text = "one one two"
    assert wordfreq.top_words(text, 99) == [("one", 2), ("two", 1)]
    assert report.build_report(text, 99) == "TOP-WORDS\none: 2\ntwo: 1"


# ---------------------------------------------------------------------------
# 第二棒增补用例（12 个）：边界处理增强（Unicode 混入/超大 n/超长文本）、
# API 直接调用层边界、默认参数契约与输出结构契约。既有 9 用例保持原样。
# ---------------------------------------------------------------------------


def test_empty_text_direct_top_words():
    """第二棒 边界：空文本直接调用上游 API -> 空列表。"""
    assert wordfreq.top_words("", 5) == []


def test_non_positive_n_direct_top_words():
    """第二棒 边界：n=0 / 负数直接调用上游 API -> 空列表。"""
    text = "a b a"
    assert wordfreq.top_words(text, 0) == []
    assert wordfreq.top_words(text, -7) == []


def test_unicode_letters_and_emoji_act_as_separators():
    """第二棒 边界：Unicode 字母/emoji/全角标点一律充当分隔符，不并入词。

    - "café" 中 é 截断 -> caf；caf 计 3 次；
    - CJK、em-dash、全角标点、emoji 均为分隔符；
    - 土耳其 İ 在提取阶段即被排除（casefold 不影响分隔语义）。
    """
    assert wordfreq.top_words("café café caf", 5) == [("caf", 3)]
    assert wordfreq.top_words("中文word中文word", 5) == [("word", 2)]
    assert wordfreq.top_words("word—word、word！word", 5) == [("word", 4)]
    assert wordfreq.top_words("😀word😀word", 5) == [("word", 2)]
    assert wordfreq.top_words("goİgo", 5) == [("go", 2)]


def test_huge_n_safe_direct_and_report():
    """第二棒 边界：超大 n（10**9）在 API 与报告两层均安全截断。"""
    text = "b a b c a"
    assert wordfreq.top_words(text, 10**9) == [("a", 2), ("b", 2), ("c", 1)]
    assert report.build_report(text, 10**9) == "TOP-WORDS\na: 2\nb: 2\nc: 1"


def test_very_long_text_correctness():
    """第二棒 边界：超长文本（约 52 万字符）计数与排序仍精确。"""
    text = "ab " * 100_000 + "cd " * 50_000 + "ef " * 25_000
    assert wordfreq.top_words(text, 10) == [
        ("ab", 100_000), ("cd", 50_000), ("ef", 25_000),
    ]
    assert report.build_report(text, 2) == "TOP-WORDS\nab: 100000\ncd: 50000"


def test_strict_count_descending_order():
    """第二棒 排序：混合频次严格按次数降序（非字母序主导）。"""
    text = "z z z y y x"
    assert wordfreq.top_words(text, 3) == [("z", 3), ("y", 2), ("x", 1)]


def test_single_word_text():
    """第二棒 边界：单词文本 -> 单元素结果（API 与报告两层）。"""
    assert wordfreq.top_words("solo", 1) == [("solo", 1)]
    assert report.build_report("solo", 1) == "TOP-WORDS\nsolo: 1"


def test_n_equals_and_less_than_distinct_words():
    """第二棒 边界：n == 去重词数返回全部；n < 词数取前 n（同频字母序）。"""
    text = "c b a c b a a"  # a:3, b:2, c:2（b/c 同频，b 在前）
    assert wordfreq.top_words(text, 3) == [("a", 3), ("b", 2), ("c", 2)]
    assert wordfreq.top_words(text, 2) == [("a", 3), ("b", 2)]


def test_report_default_n_is_five():
    """第二棒 契约：build_report 默认 n=5 —— 不传与显式传 5 等价。"""
    text = "aa bb cc dd ee ff gg"  # 全部同频 1 次，字母序
    assert report.build_report(text) == report.build_report(text, 5)
    assert report.build_report(text) == "TOP-WORDS\naa: 1\nbb: 1\ncc: 1\ndd: 1\nee: 1"


def test_whitespace_variants_are_separators():
    """第二棒 边界：换行/制表/连续空白均分隔词；同频按字母序。"""
    text = "b\nb\ta a  b"
    assert wordfreq.top_words(text, 5) == [("b", 3), ("a", 2)]


def test_report_no_trailing_newline_and_line_count():
    """第二棒 契约：报告不以换行结尾；行数 == 1 + 词数。"""
    text = "p q p r p q"  # p:3, q:2, r:1
    out = report.build_report(text, 3)
    assert not out.endswith("\n")
    assert out.splitlines() == ["TOP-WORDS", "p: 3", "q: 2", "r: 1"]


def test_casefold_ascii_variants_merge():
    """第二棒 契约：任意 ASCII 大小写变体归并计数、返回小写。"""
    text = "AbC aBc ABC abc"
    assert wordfreq.top_words(text, 5) == [("abc", 4)]
    assert report.build_report(text, 5) == "TOP-WORDS\nabc: 4"


if __name__ == "__main__":
    tests = sorted(
        (name, obj) for name, obj in globals().items()
        if name.startswith("test_") and callable(obj)
    )
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print(f"{len(tests)} tests passed")
