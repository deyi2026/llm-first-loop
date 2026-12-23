"""report: 生成确定性词频文本报告（下游模块）。

真实 import 上游 wordfreq 模块并调用其 top_words；
不复制上游逻辑，输出完全由上游 API 结果派生，保证确定性。
"""

from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """生成词频报告文本。

    首行固定为 "TOP-WORDS"；随后每个词一行，格式 f"{word}: {count}"；
    无词时仅返回 "TOP-WORDS"。输出以 "\\n".join 构造、不以换行结尾，
    同输入同输出，结果确定。
    """
    words = top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
