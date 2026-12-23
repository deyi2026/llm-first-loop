"""report -- 下游模块：基于上游 wordfreq.top_words 渲染词频报告。

真实依赖：通过 import 导入上游模块 wordfreq，build_report 每次调用时
实际调用其 top_words API（经模块属性动态查找，可被契约测试 spy 探针验证）。

输出契约（第二棒增强：语义显式化，外部行为保持不变）：
- 首行固定为 ``TOP-WORDS``；
- 随后每个词一行，格式 ``f"{word}: {count}"``；
- 无词（空文本/全分隔符/``n <= 0``）时仅返回首行；
- 输出确定性：以 ``"\\n".join`` 构造，不以换行结尾；
- 超大 ``n``：与上游一致安全截断，报告行数以去重词数为上界；
- 超长文本：行构造 O(词数)，``join`` O(输出总长)。
"""

import wordfreq
from wordfreq import WordCount

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """渲染 ``text`` 的词频报告（默认取前 5 个词）。

    Args:
        text: 任意字符串；词定义与排序契约完全由上游
            ``wordfreq.top_words`` 决定（仅 ASCII 词、casefold
            归一、次数降序同频字母升序）。
        n: 报告词数上限，默认 5；``n <= 0`` 仅返回首行；
            超大值安全（自动截断到去重词数）。

    Returns:
        str: 首行 ``TOP-WORDS``，随后每行 ``"{word}: {count}"``；
        无词时仅首行；不以换行结尾。

    Examples:
        >>> build_report("b a b", 2)
        'TOP-WORDS\\nb: 2\\na: 1'
    """
    words: list[WordCount] = wordfreq.top_words(text, n)
    return _render(words)


def _render(words: list[WordCount]) -> str:
    """把 ``(word, count)`` 列表渲染为报告文本（纯函数，便于独立测试）。"""
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
