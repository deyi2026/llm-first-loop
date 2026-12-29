"""report: 基于 wordfreq.top_words 生成确定性高频词报告。"""

import wordfreq

HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """返回报告文本：首行固定 TOP-WORDS，随后每行 f"{word}: {count}"。

    无词时仅返回 "TOP-WORDS"。输出以 "\\n".join 构造，不以换行结尾，
    同输入同输出，确定性可复现。
    """
    pairs = wordfreq.top_words(text, n)
    lines = [HEADER]
    for word, count in pairs:
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
