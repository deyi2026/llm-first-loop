"""wordfreq — 上游模块：ASCII 词频统计。

规格:
- 仅 ASCII 字母(a-z, A-Z)连续序列算一个词；数字/标点/空白均为分隔符
- 大小写不敏感: 按 casefold 归一计数, 返回小写词
- 按出现次数降序排序; 次数相同按字母序升序
- n <= 0 或 text 为空/全分隔符时返回空列表
"""

import re
from collections import Counter

_ASCII_WORD = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 text 中 ASCII 词的频次, 返回前 n 个 (word, count) 元组列表。

    返回列表按 count 降序、同频按 word 字母序升序;
    n <= 0 或无有效词时返回 []。
    """
    if not isinstance(text, str) or n <= 0:
        return []
    counts = Counter(m.group(0).casefold() for m in _ASCII_WORD.finditer(text))
    if not counts:
        return []
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:n]
