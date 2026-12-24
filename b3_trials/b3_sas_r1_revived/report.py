"""Deterministic top-words report (downstream module).

Really imports the upstream ``wordfreq`` module and calls its ``top_words``
API; this module is the consumer side of the cross-module contract.
"""

from __future__ import annotations

import wordfreq

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build a deterministic multi-line report from ``text``.

    The first line is always ``TOP-WORDS``; each following line is
    ``f"{word}: {count}"`` for one word reported by ``wordfreq.top_words``.
    With no words (or ``n <= 0``) the result is exactly ``TOP-WORDS``.
    Lines are joined with newlines and the output never ends with a newline.
    """
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in wordfreq.top_words(text, n))
    return "\n".join(lines)
