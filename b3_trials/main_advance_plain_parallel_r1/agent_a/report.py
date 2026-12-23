"""Downstream module: builds a deterministic top-words report.

Genuinely depends on the upstream module ``wordfreq``: every report
is built by importing and calling ``wordfreq.top_words``.
"""

from .wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    """Return a deterministic report of the top ``n`` words in ``text``.

    First line is exactly ``"TOP-WORDS"``; each subsequent line is
    ``f"{word}: {count}"``. Built with ``"\n".join`` and without a
    trailing newline. With no words (empty/separator-only text or
    ``n <= 0``) the report is just ``"TOP-WORDS"``.
    """
    words = top_words(text, n)
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
