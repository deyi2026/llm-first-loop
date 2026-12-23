"""下游模块：词频报告构建。

真实 import 上游模块 wordfreq，并调用其 top_words 实现。
"""

from __future__ import annotations

from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """构建确定性词频报告文本。

    首行固定为 "TOP-WORDS"；随后每个词一行，格式 f"{word}: {count}"；
    无词时仅返回 "TOP-WORDS"。以 "\\n".join 构造，不以换行结尾。
    """
    pairs = top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in pairs)
    return "\n".join(lines)
