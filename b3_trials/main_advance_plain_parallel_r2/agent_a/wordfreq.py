"""上游模块：ASCII 英文词频统计。

规格：
- 仅连续 ASCII 字母(a-z A-Z)序列算一个词；数字/标点/空白均为分隔符
- 按 casefold 归一计数，返回小写
- 按出现次数降序；次数相同按字母序升序
- n<=0 或 text 为空/全分隔符时返回空列表
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 text 中 ASCII 英文词的词频，返回前 n 个 (word, count) 元组。

    排序规则：出现次数降序；次数相同按词的字母序升序。
    n<=0、text 为空或不包含任何 ASCII 字母词时返回空列表。
    """
    if n <= 0:
        return []
    if not text:
        return []
    counts: dict[str, int] = {}
    for raw in _WORD_RE.findall(text):
        key = raw.casefold()
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return []
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
