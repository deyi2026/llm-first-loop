"""上游模块：ASCII 词频统计。

规格：
- 仅 ASCII 字母（a-z A-Z）连续序列算一个词；数字/标点/空白均为分隔符
- 大小写不敏感（按 casefold 归一计数，返回小写）
- 按出现次数降序；次数相同按字母序升序
- n<=0 或 text 为空/全分隔符时返回空列表
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 text 中 ASCII 词频，返回前 n 个 (word, count)。

    排序：次数降序，同次数按字母序升序；无词或 n<=0 时返回 []。
    """
    if n <= 0 or not text:
        return []
    counts: dict[str, int] = {}
    for token in _WORD_RE.findall(text):
        word = token.casefold()
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
