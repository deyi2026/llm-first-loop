"""Downstream module: deterministic report built on top of wordfreq.top_words.

This module performs a real import of the upstream module ``wordfreq`` and
delegates all counting and ordering decisions to its ``top_words`` API.
"""

from wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    """Return a deterministic multi-line report of the top words in ``text``.

    Layout:
        TOP-WORDS
        <word>: <count>
        ...

    The first line is always exactly ``"TOP-WORDS"``; each following line is
    ``f"{word}: {count}"`` for one pair returned by ``top_words``. When there
    are no words to report (empty / all-separator text, or ``n <= 0``), the
    result is just ``"TOP-WORDS"``. Output is built with ``"\\n".join`` and
    carries no trailing newline: same input always yields the same string.
    """
    pairs = top_words(text, n)
    if not pairs:
        return "TOP-WORDS"
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in pairs)
    return "\n".join(lines)
