"""wordfreq -- 上游模块：ASCII 词频统计。

B3 trial shared_api/serial/repeat2 (shared_api_serial_r2)。

规格：
- 词 = 仅由 ASCII 字母（a-z, A-Z）组成的连续序列；
  数字/标点/空白及一切非 ASCII 字母字符均为分隔符
- 大小写不敏感：按 casefold 归一计数，返回小写
- 排序：出现次数降序；次数相同按字母序升序
- n <= 0 或 text 为空/全分隔符时返回空列表
"""

import re
from collections import Counter

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回 text 中词频最高的前 n 个词，形如 [(word, count), ...]。"""
    if n <= 0 or not text:
        return []
    counts = Counter(word.casefold() for word in _WORD_RE.findall(text))
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
