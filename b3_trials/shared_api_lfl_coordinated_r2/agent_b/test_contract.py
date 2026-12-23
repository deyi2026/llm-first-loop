"""wordfreq <-> report 跨模块契约独立测试。

覆盖 6+ 用例:
1. 跨模块契约: build_report 对已知输入的逐字符精确输出
2. 下游输出与直接调用 top_words 一致 + 真实调用上游 API 的契约证明(mock 注入)
3. 空文本 / 全标点输入 -> "TOP-WORDS"
4. n <= 0 -> "TOP-WORDS"
5. 并列频次按字母序稳定
6. 大小写折叠计数合并
7. 分隔符语义(数字/标点/空白)
"""

import unittest
from unittest import mock

import report
import wordfreq


class TestTopWordsContract(unittest.TestCase):
    """上游 top_words 规格与边界。"""

    def test_separators_are_non_letters(self):
        # 数字/标点/空白均为分隔符; 只有 ASCII 字母序列成词
        self.assertEqual(
            wordfreq.top_words("ab12cd,ef--gh;i j", 10),
            [("ab", 1), ("cd", 1), ("ef", 1), ("gh", 1), ("i", 1), ("j", 1)],
        )

    def test_order_count_desc_then_alpha_asc(self):
        # 次数降序; 同次数按字母序升序(并列频次顺序稳定)
        self.assertEqual(
            wordfreq.top_words("pear pear dog dog dog apple apple", 10),
            [("dog", 3), ("apple", 2), ("pear", 2)],
        )

    def test_non_positive_n_returns_empty(self):
        self.assertEqual(wordfreq.top_words("a b c", 0), [])
        self.assertEqual(wordfreq.top_words("a b c", -2), [])


class TestCrossModuleContract(unittest.TestCase):
    """下游 report 真实调用上游 wordfreq 的契约。"""

    def test_build_report_exact_full_text(self):
        # 已知输入的逐字符精确断言
        text = "to be or not to be"
        expected = "TOP-WORDS\nbe: 2\nto: 2\nnot: 1\nor: 1"
        actual = report.build_report(text, 4)
        self.assertEqual(actual, expected)
        self.assertFalse(actual.endswith("\n"))

    def test_report_lines_match_direct_top_words(self):
        # build_report 的词行与直接调用 top_words 完全一致
        text = "alpha Beta beta GAMMA gamma delta"
        pairs = wordfreq.top_words(text, 3)
        expected = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in pairs])
        self.assertEqual(report.build_report(text, 3), expected)

    def test_report_really_invokes_upstream_api(self):
        # 契约证明: 注入哨兵返回值, build_report 输出随之变化且参数如实透传
        # -> 下游确实调用了 wordfreq.top_words, 而非自带复制逻辑
        sentinel = [("zzz-sentinel", 42)]
        with mock.patch.object(wordfreq, "top_words", return_value=sentinel) as fake:
            actual = report.build_report("anything", 7)
        fake.assert_called_once_with("anything", 7)
        self.assertEqual(actual, "TOP-WORDS\nzzz-sentinel: 42")


class TestEdgeAndCaseFolding(unittest.TestCase):
    """空输入 / 非正 n / 默认 n / 大小写折叠。"""

    def test_empty_and_punctuation_only_text(self):
        self.assertEqual(report.build_report(""), "TOP-WORDS")
        self.assertEqual(report.build_report("!!! ... ,,, ---"), "TOP-WORDS")
        self.assertEqual(report.build_report("123 456 789"), "TOP-WORDS")

    def test_non_positive_n(self):
        text = "alpha alpha beta"
        self.assertEqual(report.build_report(text, 0), "TOP-WORDS")
        self.assertEqual(report.build_report(text, -1), "TOP-WORDS")

    def test_default_n_is_five(self):
        text = "whisky whisky whisky vodka vodka rum rum gin gin ale ale port"
        # whisky:3, 其余各 2; 前 5 = whisky + 字母序 ale gin rum vodka
        expected = "TOP-WORDS\nwhisky: 3\nale: 2\ngin: 2\nrum: 2\nvodka: 2"
        self.assertEqual(report.build_report(text), expected)

    def test_casefold_merges_counts(self):
        text = "MixedCase mixedcase MIXEDCASE MiXeDcAsE"
        self.assertEqual(wordfreq.top_words(text, 5), [("mixedcase", 4)])
        self.assertEqual(report.build_report(text, 5), "TOP-WORDS\nmixedcase: 4")


if __name__ == "__main__":
    unittest.main()
