"""上游模块：词频统计（B3 试验 shared_api/plain_parallel_r2, Agent A）。

仅连续 ASCII 字母序列（a-z, A-Z）算一个词；数字、标点、空白均为分隔符。
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回 ``text`` 中出现次数最高的 ``n`` 个词，形如 (word, count)。

    - 仅连续 ASCII 字母序列（a-z, A-Z）算一个词；数字、标点、空白均为分隔符。
    - 大小写不敏感：按 casefold 归一计数，结果以小写返回。
    - 按出现次数降序排序；次数相同按词的字母序升序排列。
    - ``n <= 0`` 或 ``text`` 为空/全分隔符时返回空列表。
    """
    if n <= 0:
        return []
    if not text:
        return []
    counts: dict[str, int] = {}
    for match in _WORD_RE.finditer(text):
        word = match.group(0).casefold()
        counts[word] = counts.get(word, 0) + 1
    if not counts:
        return []
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
