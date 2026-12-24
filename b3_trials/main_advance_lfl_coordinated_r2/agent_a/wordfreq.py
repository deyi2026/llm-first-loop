"""wordfreq — 上游词频统计模块（B3 试验 main_advance_lfl_coordinated_r2 / Agent A）。

规格：
- 仅连续 ASCII 字母序列（a-z, A-Z）算一个词；
  数字、标点、空白等一切非 ASCII 字母字符均为分隔符。
- 大小写不敏感：按 casefold 归一计数，返回小写词形。
- 排序：按出现次数降序；次数相同按字母序升序。
- n <= 0 或 text 为空/全分隔符时返回空列表。
"""

from collections import Counter


def _is_ascii_letter(ch: str) -> bool:
    """判断单个字符是否为 ASCII 字母（a-z / A-Z）。

    显式使用 ASCII 区间比较，避免 str.isalpha() 把非 ASCII 字母
    （如带音标字母、希腊字母等）误判为词内字符。
    """
    return "a" <= ch <= "z" or "A" <= ch <= "Z"


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """统计 text 中频次最高的前 n 个词。

    切分/归一/排序规则见模块 docstring。

    Args:
        text: 待统计文本。
        n: 返回词数上限；n <= 0 时返回空列表。

    Returns:
        list[tuple[str, int]]: 已按（次数降序, 字母序升序）排序的
        (词, 次数) 列表，词形为小写；长度不超过 n；无词时为空列表。
    """
    if n <= 0:
        return []
    if not text:
        return []

    words: list[str] = []
    current: list[str] = []
    for ch in text:
        if _is_ascii_letter(ch):
            current.append(ch.casefold())
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))

    if not words:
        return []

    counts = Counter(words)
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:n]
