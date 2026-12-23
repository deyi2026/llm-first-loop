"""wordfreq: 从文本中提取高频词（上游模块）。

规则：
- 仅连续 ASCII 字母序列（a-z A-Z）算一个词
- 数字、标点、空白均视为分隔符
- 大小写不敏感：按 casefold 归一计数，返回小写
- 按出现次数降序排列；次数相同按字母序升序
- n<=0 或 text 为空/全分隔符时返回空列表
"""

import re

_ASCII_WORD = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回按频次排序的 top-n 词列表 [(word, count), ...]。

    词定义为连续 ASCII 字母序列，按 casefold 归一为小写后计数；
    结果按出现次数降序，次数相同按字母序升序；
    n<=0 或文本中没有词时返回空列表。
    """
    if n <= 0:
        return []
    if not text:
        return []
    counts: dict[str, int] = {}
    for token in _ASCII_WORD.findall(text):
        word = token.casefold()
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
