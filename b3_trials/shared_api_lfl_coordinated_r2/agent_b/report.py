"""report — 下游模块: 真实 import 上游 wordfreq 并调用 top_words 生成词频报告。"""

from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """生成确定性词频报告。

    首行固定为 "TOP-WORDS"; 随后每个词一行, 格式 f"{word}: {count}"。
    无词时仅返回 "TOP-WORDS"。以 "\\n".join 构造, 不以换行结尾。
    """
    words = top_words(text, n)
    if not words:
        return _HEADER
    return "\n".join([_HEADER] + [f"{word}: {count}" for word, count in words])
