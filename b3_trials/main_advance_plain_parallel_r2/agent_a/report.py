"""下游模块：构造词频报告，真实导入并调用上游 wordfreq.top_words。"""

from __future__ import annotations

from b3_trials.main_advance_plain_parallel_r2.agent_a.wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    """返回确定性报告文本：首行固定 "TOP-WORDS"，随后每词一行 f"{word}: {count}"。

    无词时仅返回 "TOP-WORDS"。以 "\\n".join 构造，不以换行结尾；
    同输入必得同输出。
    """
    lines = ["TOP-WORDS"]
    for word, count in top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
