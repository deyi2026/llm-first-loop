"""下游模块 report：基于上游 wordfreq.top_words 构建词频报告文本。

真实 ``import wordfreq`` 并以 ``wordfreq.top_words(...)`` 调用上游 API，不复制实现。
输出确定性：同输入恒同输出；以 ``"\n".join`` 构造，且不以换行结尾。
"""

import wordfreq

__all__ = ["build_report"]

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """构建词频报告文本。

    首行固定为 ``"TOP-WORDS"``；随后每个词一行，格式 ``f"{word}: {count}"``。
    无词可输出（含 ``n <= 0``、空文本、全分隔符）时仅返回 ``"TOP-WORDS"``。
    """
    ranked = wordfreq.top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in ranked)
    return "\n".join(lines)
