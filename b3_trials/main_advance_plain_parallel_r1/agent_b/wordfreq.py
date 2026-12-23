"""wordfreq — 词频统计（上游模块，Agent B）。

规格：
- 仅 ASCII 字母（a-z, A-Z）连续序列算一个词；数字、标点、空白均为分隔符。
- 大小写不敏感：按 casefold 归一计数，返回小写。
- 排序：出现次数降序；同频按字母序升序。
- n <= 0 或 text 为空/全分隔符时返回空列表。
"""

from __future__ import annotations

import re
from collections import Counter

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回出现次数最高的前 n 个词 [(word, count), ...]。

    计数大小写不敏感（casefold 归一，返回小写）；
    次数降序，同频按字母序升序；n<=0 或无词（空文本/全分隔符）返回 []。
    """
    if n <= 0 or not text:
        return []
    counts = Counter(w.casefold() for w in _WORD_RE.findall(text))
    if not counts:
        return []
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
