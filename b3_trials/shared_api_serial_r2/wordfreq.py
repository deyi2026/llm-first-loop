"""wordfreq: 统计文本中的高频 ASCII 词。

契约：
- 仅 ASCII 字母（a-z A-Z）连续序列算一个词；数字/标点/空白均为分隔符。
- 大小写不敏感：按 casefold 归一计数，返回小写词。
- 排序：出现次数降序；次数相同按字母序升序。
- n <= 0 或 text 为空/全分隔符时返回空列表。
"""


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """返回 (词, 次数) 列表：按次数降序、同频按字母序升序，最多 n 个。"""
    if n <= 0 or not text:
        return []
    counts: dict[str, int] = {}
    letters: list[str] = []
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            letters.append(ch.casefold())
            continue
        if letters:
            word = "".join(letters)
            counts[word] = counts.get(word, 0) + 1
            letters = []
    if letters:
        word = "".join(letters)
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:n]
