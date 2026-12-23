"""下游模块：报告构建（B3 试验 shared_api/plain_parallel_r2, Agent A）。

真实 import wordfreq 并调用其 top_words；输出确定性。
"""

from __future__ import annotations

from wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    """构建确定性的词频报告。

    首行固定为 ``"TOP-WORDS"``；随后每个词一行，格式 ``f"{word}: {count}"``。
    无词时仅返回 ``"TOP-WORDS"``。以 ``"\\n".join`` 构造，结尾不带换行。
    """
    pairs = top_words(text, n)
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in pairs)
    return "\n".join(lines)
