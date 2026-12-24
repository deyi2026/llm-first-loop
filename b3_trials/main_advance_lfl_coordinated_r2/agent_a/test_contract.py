"""test_contract — 跨模块契约测试（B3 试验 main_advance_lfl_coordinated_r2 / Agent A）。

验证下游 report.build_report 与上游 wordfreq.top_words 的真实调用契约：
精确格式、双模块一致性、空输入、n<=0、并列排序、大小写折叠合并，
以及 n 截断与分隔符边界（补充用例）。
"""

# 包导入优先（qualified：sys.modules 键唯一，避免多 Agent 同名顶层模块在单
# pytest 进程内互相污染）；直接执行本文件（非包上下文）时回退同目录导入。
try:
    from b3_trials.main_advance_lfl_coordinated_r2.agent_a import report, wordfreq
except ImportError:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import report
    import wordfreq

import unittest


class TestWordfreqReportContract(unittest.TestCase):
    """wordfreq（上游）<-> report（下游）跨模块契约。"""

    # 用例1：跨模块契约——已知输入逐字符精确断言
    def test_build_report_exact_known_input(self):
        text = "Hello world, hello LFL! lfl LFL"
        # 切词: hello world hello lfl lfl lfl -> lfl:3, hello:2, world:1
        expected = "TOP-WORDS\nlfl: 3\nhello: 2\nworld: 1"
        self.assertEqual(report.build_report(text), expected)

    # 用例2：report 与 top_words 直接调用一致（下游真实调用上游契约证明）
    def test_build_report_matches_top_words_directly(self):
        text = "alpha Beta gamma alpha beta DELTA delta"
        for n in (1, 2, 3, 10):
            top = wordfreq.top_words(text, n)
            expected = "\n".join(["TOP-WORDS"] + [f"{w}: {c}" for w, c in top])
            self.assertEqual(report.build_report(text, n), expected)
        # 顺带锁定该输入的上游排序契约
        self.assertEqual(
            wordfreq.top_words(text, 10),
            [("alpha", 2), ("beta", 2), ("delta", 2), ("gamma", 1)],
        )

    # 用例3：空文本 / 全标点 / 纯空白 / 纯数字
    def test_empty_and_separator_only_inputs(self):
        for text in ("", "!!! ,,, ...", "   \t\n  ", "123 456"):
            self.assertEqual(report.build_report(text), "TOP-WORDS")
            self.assertEqual(wordfreq.top_words(text, 5), [])

    # 用例4：n <= 0
    def test_non_positive_n(self):
        text = "apple banana apple"
        self.assertEqual(report.build_report(text, 0), "TOP-WORDS")
        self.assertEqual(wordfreq.top_words(text, 0), [])
        self.assertEqual(wordfreq.top_words(text, -3), [])

    # 用例5：并列频次按字母序升序
    def test_ties_sorted_alphabetically(self):
        text = "zebra mango apple zebra mango apple kiwi"
        self.assertEqual(
            wordfreq.top_words(text, 5),
            [("apple", 2), ("mango", 2), ("zebra", 2), ("kiwi", 1)],
        )
        self.assertEqual(
            report.build_report(text, 5),
            "TOP-WORDS\napple: 2\nmango: 2\nzebra: 2\nkiwi: 1",
        )

    # 用例6：大小写折叠合并计数，返回小写
    def test_casefold_merges_counts(self):
        text = "Tree TREE tree TrEe leaf"
        self.assertEqual(wordfreq.top_words(text, 5), [("tree", 4), ("leaf", 1)])
        self.assertEqual(report.build_report(text), "TOP-WORDS\ntree: 4\nleaf: 1")

    # 用例7（补充）：n 截断返回数量
    def test_n_limits_result_length(self):
        text = "a b c a b c a"
        # a:3, b:2, c:2（b/c 并列按字母序 b 在前）
        self.assertEqual(wordfreq.top_words(text, 2), [("a", 3), ("b", 2)])
        self.assertEqual(len(wordfreq.top_words(text, 1)), 1)
        self.assertEqual(report.build_report(text, 2), "TOP-WORDS\na: 3\nb: 2")

    # 用例8（补充）：数字/标点均为分隔符
    def test_digits_and_punct_are_separators(self):
        text = "abc123def,gh!ij"
        self.assertEqual(
            wordfreq.top_words(text, 10),
            [("abc", 1), ("def", 1), ("gh", 1), ("ij", 1)],
        )


if __name__ == "__main__":
    unittest.main()
