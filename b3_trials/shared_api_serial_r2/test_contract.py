"""test_contract -- 跨模块契约测试（wordfreq -> report）。

B3 trial shared_api/serial/repeat2 (shared_api_serial_r2)。
由父会话执行 pytest。覆盖：跨模块契约逐字符断言、下游真实调用
上游 API 的证明、空文本/全分隔符、n<=0、同频字母序、casefold
合并、确定性输出、分隔符边界、默认 n=5 截断。
"""

import report
import wordfreq


def test_cross_module_contract_exact_text():
    """契约1：已知输入下 build_report 输出逐字符精确断言（首行 TOP-WORDS + 精确词行）。"""
    text = "apple banana apple cherry banana apple"
    # apple=3, banana=2, cherry=1
    expected = "TOP-WORDS\napple: 3\nbanana: 2\ncherry: 1"
    assert report.build_report(text, 3) == expected


def test_report_matches_top_words_direct_call():
    """契约2：build_report 输出 == 直接调用 wordfreq.top_words 后按同格式重建。"""
    text = "the quick the lazy the dog quick dog"
    top = wordfreq.top_words(text, 5)
    rebuilt = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in top])
    assert report.build_report(text, 5) == rebuilt


def test_report_actually_invokes_upstream_api(monkeypatch):
    """契约2加强：spy 侦测证明 report 在调用时真实调用了 wordfreq.top_words。"""
    calls = []
    real_top_words = wordfreq.top_words

    def spy(text, n):
        calls.append((text, n))
        return real_top_words(text, n)

    monkeypatch.setattr(wordfreq, "top_words", spy)
    out = report.build_report("b a b", 5)
    assert calls == [("b a b", 5)]
    assert out == "TOP-WORDS\nb: 2\na: 1"


def test_empty_and_punct_only_header_only():
    """边界3：空文本/全标点/纯数字/纯空白输入 -> 仅 "TOP-WORDS" 且无尾换行。"""
    for text in ("", "!!! ,,, ... ;;; ===", "123 456 789", " \t\n "):
        out = report.build_report(text)
        assert out == "TOP-WORDS"
        assert not out.endswith("\n")


def test_non_positive_n_header_only():
    """边界4：n<=0 -> build_report 仅 "TOP-WORDS"，top_words 返回空列表。"""
    assert report.build_report("alpha beta alpha", 0) == "TOP-WORDS"
    assert report.build_report("alpha beta alpha", -3) == "TOP-WORDS"
    assert wordfreq.top_words("alpha beta alpha", 0) == []
    assert wordfreq.top_words("alpha beta alpha", -3) == []


def test_tie_frequency_alphabetical_order():
    """边界5：同频词按字母序升序，顺序稳定。"""
    text = "banana apple cherry apple cherry banana"
    # 三词同频各 2 次 -> apple, banana, cherry
    assert wordfreq.top_words(text, 3) == [("apple", 2), ("banana", 2), ("cherry", 2)]
    assert report.build_report(text, 3) == "TOP-WORDS\napple: 2\nbanana: 2\ncherry: 2"


def test_casefold_merges_counts():
    """边界6：MixedCase 与 mixedcase 经 casefold 合并计数并返回小写。"""
    text = "MixedCase mixedcase MIXEDCASE Other"
    assert wordfreq.top_words(text, 5) == [("mixedcase", 3), ("other", 1)]
    assert report.build_report(text, 5) == "TOP-WORDS\nmixedcase: 3\nother: 1"


def test_deterministic_output_and_no_trailing_newline():
    """契约：同输入同输出；"\\n".join 构造且不以换行结尾。"""
    text = "delta beta delta gamma beta delta"
    first = report.build_report(text, 2)
    second = report.build_report(text, 2)
    assert first == second
    assert first == "TOP-WORDS\ndelta: 3\nbeta: 2"
    assert not first.endswith("\n")


def test_digits_punct_underscore_are_separators():
    """边界：数字/标点/下划线均为分隔符（词在分隔符处断开）。"""
    text = "ab1cd ab_cd, ef;ef ef"
    # ab, cd, ab, cd, ef, ef, ef -> ef=3, ab=2, cd=2
    assert wordfreq.top_words(text, 3) == [("ef", 3), ("ab", 2), ("cd", 2)]
    assert report.build_report(text, 3) == "TOP-WORDS\nef: 3\nab: 2\ncd: 2"


def test_default_n_is_5_and_truncation():
    """契约：默认 n=5；词数超过 n 时截断到前 n 个。"""
    text = "one two three four five six seven"
    out = report.build_report(text)  # 默认 n=5
    assert out == "TOP-WORDS\nfive: 1\nfour: 1\none: 1\nseven: 1\nsix: 1"
