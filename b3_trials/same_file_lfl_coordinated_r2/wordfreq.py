"""wordfreq -- 上游模块：ASCII 词频统计。

契约（第二棒增强：边界语义显式化 + 结构优化，外部行为保持不变）：
- 词定义：仅连续 ASCII 字母序列（a-z / A-Z）视为一个词；
  数字、标点、空白以及一切非 ASCII 字符（重音字母、CJK、
  emoji、全角标点等）一律充当分隔符；
- 大小写不敏感：按 casefold 归一计数，返回小写词；
- 排序：按出现次数降序；次数相同按字母序升序（确定性全序）；
- 边界：``n <= 0`` 或 text 为空/全分隔符时返回空列表；
  ``n`` 超过去重词数时安全截断返回全部词，超大 ``n``
  （如 10**9）同样安全——结果规模以去重词数为上界；
- 规模：超长文本单次正则扫描 O(len(text))，计数走
  collections.Counter 的 C 加速路径，内存 O(去重词数)。
"""

import re
from collections import Counter

# 仅匹配 ASCII 字母；数字/标点/空白/非 ASCII（Unicode 字母等）一律充当分隔符。
_WORD_RE: re.Pattern[str] = re.compile(r"[A-Za-z]+")

# 类型别名：对外 API 面保持 (str, int) -> list[tuple[str, int]] 不变。
WordCount = tuple[str, int]


def _freq_sorted(counts: Counter[str]) -> list[WordCount]:
    """按 ``(-次数, 词)`` 全序排序：同频词按字母序升序，输出确定。"""
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def top_words(text: str, n: int) -> list[WordCount]:
    """返回 ``text`` 中出现次数最高的 ``n`` 个词（次数降序，同次数按词升序）。

    Args:
        text: 任意字符串，可为空；数字/标点/空白/一切非 ASCII
            字符均作为分隔符，不影响 ASCII 词的提取与计数。
        n: 返回词数上限；``n <= 0`` 直接返回 ``[]``；可为任意大
            整数（安全截断到去重词数）。

    Returns:
        list[tuple[str, int]]: ``(word, count)`` 列表，按
        ``(-count, word)`` 全序排列；空文本/全分隔符返回 ``[]``。

    Examples:
        >>> top_words("Hello world! Hello PYTHON", 2)
        [('hello', 2), ('world', 1)]
        >>> top_words("", 5)
        []
    """
    if n <= 0:
        return []
    if not text:
        return []

    counts: Counter[str] = Counter()
    counts.update(raw.casefold() for raw in _WORD_RE.findall(text))
    return _freq_sorted(counts)[:n]
