"""report — 下游词频报告模块（B3 试验 main_advance_lfl_coordinated_r2 / Agent A）。

真实 import 上游模块 wordfreq 并调用其 top_words 完成统计，
将结果格式化为确定性多行文本报告。
"""

try:
    # 包导入（pytest 收集）时相对导入本包上游
    from . import wordfreq
except ImportError:  # 直接以顶层模块运行时同目录导入
    import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """基于 wordfreq.top_words(text, n) 生成词频报告。

    格式契约：
    - 首行固定为 "TOP-WORDS"；
    - 随后每个词一行，格式 f"{word}: {count}"（词与次数均来自上游
      top_words 的排序结果）；
    - 无词时仅返回 "TOP-WORDS"；
    - 输出确定性：以 "\\n".join 构造，不以换行结尾。

    Args:
        text: 待统计文本。
        n: 传给 top_words 的词数上限，默认 5。

    Returns:
        str: 报告文本（不以换行结尾）。
    """
    top = wordfreq.top_words(text, n)
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in top)
    return "\n".join(lines)
