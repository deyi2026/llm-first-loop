"""上游模块：ASCII 词频统计。

提供 top_words(text, n)，供下游 report 模块真实 import 并调用。
"""

from __future__ import annotations

import re

_WORD_PATTERN = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回 text 中出现次数最高的 n 个词，形如 [(word, count), ...]。

    规则：
    - 仅连续 ASCII 字母序列（a-z A-Z）算一个词；数字/标点/空白均为分隔符
    - 大小写不敏感：按 casefold 归一计数，返回小写
    - 按出现次数降序；次数相同按字母序升序
    - n <= 0 或 text 为空/全分隔符时返回空列表
    """
    if n <= 0 or not text:
        return []

    counts: dict[str, int] = {}
    for raw in _WORD_PATTERN.findall(text):
        word = raw.casefold()
        counts[word] = counts.get(word, 0) + 1

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
