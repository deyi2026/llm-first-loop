"""TOP-WORDS report rendering.

Downstream module: really imports the upstream ``wordfreq`` module and
delegates all counting/ordering to ``wordfreq.top_words``. Output is
deterministic: same input always yields the same string, built with
``"\n".join`` and never ending with a newline.
"""

import wordfreq

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build a deterministic TOP-WORDS report from ``text``.

    The first line is always ``TOP-WORDS``. Each word returned by
    ``wordfreq.top_words`` contributes one line ``f"{word}: {count}"``.
    When there are no words the result is exactly ``TOP-WORDS``.
    """
    top = wordfreq.top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in top)
    return "\n".join(lines)
