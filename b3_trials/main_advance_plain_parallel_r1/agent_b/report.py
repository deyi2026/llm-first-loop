"""report — 报表构造（下游模块，Agent B）。

真实 import 上游 wordfreq 并调用其 top_words。
"""

from __future__ import annotations

from .wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    """构造确定性报表。

    首行固定 "TOP-WORDS"；随后每个词一行，格式 f"{word}: {count}"。
    无词（n<=0 / 空文本 / 全分隔符）时仅返回 "TOP-WORDS"。
    以 "\\n".join 构造，不以换行结尾；同输入同输出。
    """
    lines = ["TOP-WORDS"]
    for word, count in top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
