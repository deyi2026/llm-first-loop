"""wordfreq — ASCII 词频统计（Agent B · shared_api_lfl_coordinated_r1）。

契约：
- 仅 ASCII 字母（a-z A-Z）连续序列算一个词；数字/标点/空白/其他字符均为分隔符
- 大小写不敏感：按 casefold 归一计数，返回小写
- 按出现次数降序；次数相同按字母序升序
- n <= 0 或 text 为空/全分隔符时返回空列表
"""

from __future__ import annotations

import re
from collections import Counter

# 注意：不能用 \w（会把数字/下划线算进词）；显式限定 ASCII 字母。
_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回 text 中词频最高的前 n 个词，元素为 (word, count) 元组。

    词界：连续 ASCII 字母段，其余字符一律视为分隔符。
    排序：次数降序，并列时按字母序升序（确定性）。
    """
    if n <= 0:
        return []
    if not isinstance(text, str):
        raise TypeError("text must be a str")

    tokens = [m.group().casefold() for m in _WORD_RE.finditer(text)]
    if not tokens:
        return []

    counts = Counter(tokens)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
