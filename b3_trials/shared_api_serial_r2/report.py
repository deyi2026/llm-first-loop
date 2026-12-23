"""report -- 下游模块：真实 import 上游 wordfreq 并调用其 top_words。

B3 trial shared_api/serial/repeat2 (shared_api_serial_r2)。

规格：
- build_report(text, n=5)：首行固定 "TOP-WORDS"；
  随后每个词一行，格式 f"{word}: {count}"
- 无词时仅返回 "TOP-WORDS"
- 输出确定性（同输入同输出）：以 "\n".join 构造，不以换行结尾

实现说明：以属性访问 wordfreq.top_words(...) 在调用时解析，
保持真实调用通道可被测试侦测（monkeypatch）。
"""

import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """构造词频报告文本；确定性输出，不以换行结尾。"""
    lines = ["TOP-WORDS"]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
