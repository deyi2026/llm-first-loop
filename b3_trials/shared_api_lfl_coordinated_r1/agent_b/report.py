"""report — 基于上游 wordfreq.top_words 的确定性词频报告（Agent B · shared_api_lfl_coordinated_r1）。

契约：
- 真实 import 上游模块 wordfreq 并调用其 top_words
- build_report(text, n=5)：首行固定 "TOP-WORDS"，随后每个词一行 f"{word}: {count}"
- 无词时仅返回 "TOP-WORDS"
- 输出确定性：以 "\n".join 构造，不以换行结尾
"""

from __future__ import annotations

from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """生成词频报告文本；确定性输出，无结尾换行。"""
    lines = [_HEADER]
    for word, count in top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
