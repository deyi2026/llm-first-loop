"""上游模块: 词频统计 (wordfreq.top_words)。

规格:
- 仅 ASCII 字母 (a-z, A-Z) 的连续序列算一个词; 数字、标点、空白均为分隔符
- 大小写不敏感: 计数前按 str.casefold 归一, 返回的词一律为小写
- 排序: 按出现次数降序; 次数相同按字母序升序
- 边界: n <= 0, 或 text 为空/全分隔符时返回空列表
"""

from collections import Counter

# 只有这 52 个字符能构成词; 其余一切字符(含非 ASCII 字母)都是分隔符。
_ASCII_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 text 的词频, 返回前 n 个 (word, count) 元组。

    顺序保证: 出现次数降序, 次数相同按字母序升序; 输出确定性。
    """
    if n <= 0 or not text:
        return []

    counts = Counter()
    current = []
    for ch in text:
        if ch in _ASCII_LETTERS:
            current.append(ch)
        elif current:
            counts["".join(current).casefold()] += 1
            current = []
    if current:
        counts["".join(current).casefold()] += 1

    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
