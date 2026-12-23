"""上游模块 wordfreq：ASCII 词频统计（LFL B3 shared_api/lfl_coordinated/repeat2, agent_a）。

契约要点：
- 仅连续 ASCII 字母（a-z / A-Z）序列算一个词；数字、标点、空白均作分隔符
- 大小写不敏感：按 casefold 归一计数，返回小写词
- 排序：出现次数降序；次数相同按字母序升序
- ``n <= 0`` 或 ``text`` 为空 / 全分隔符时返回空列表
"""

from __future__ import annotations

import re

__all__ = ["top_words"]

_ASCII_WORD = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 ``text`` 中 ASCII 字母词的频次，返回前 ``n`` 个 ``(word, count)`` 元组。

    排序键为 ``(-count, word)``：出现次数降序在前，同频按字母序升序在后；
    ``n <= 0`` 或无词可计（空文本 / 全分隔符）时返回 ``[]``。
    """
    if n <= 0 or not text:
        return []
    counts: dict[str, int] = {}
    for raw in _ASCII_WORD.findall(text):
        word = raw.casefold()
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
