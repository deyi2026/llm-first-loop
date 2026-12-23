"""下游模块: 词频报告 (report.build_report)。

真实 import 上游 wordfreq 并调用其 top_words —— 两个模块之间是
真实的调用关系, 而不是复制上游逻辑。
"""

import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """构造确定性词频报告文本。

    - 首行固定为 "TOP-WORDS"
    - 随后每个词一行, 格式为 f"{word}: {count}", 顺序即 top_words 的返回顺序
    - 无词时仅返回 "TOP-WORDS"
    - 以 "\\n".join 构造, 不以换行结尾; 同输入同输出
    """
    lines = ["TOP-WORDS"]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
