"""下游模块：词频报告。

真实 import 上游 wordfreq 并调用其 top_words；
输出确定性：以 "\\n".join 构造，首行固定 TOP-WORDS，不以换行结尾。
"""

from __future__ import annotations

try:
    # 包导入（pytest 收集）时相对导入本包上游
    from . import wordfreq as wordfreq_module

    top_words = wordfreq_module.top_words
except ImportError:  # 直接以顶层模块运行时同目录导入
    from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """生成词频报告文本。

    首行固定为 "TOP-WORDS"；随后每个词一行，格式 f"{word}: {count}"；
    无词时仅返回 "TOP-WORDS"；以 "\\n".join 构造，不以换行结尾。
    """
    words = top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
