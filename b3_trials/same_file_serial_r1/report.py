"""report -- deterministic TOP-WORDS report built on wordfreq.top_words.

This module really imports and calls the upstream ``wordfreq.top_words``
API; it owns no counting logic of its own. Output is deterministic for
a given input: lines are joined with "\n" and the result never ends
with a trailing newline.
"""

from __future__ import annotations

from wordfreq import top_words


def build_report(text: str, n: int = 5) -> str:
    r"""Build the report text for ``text``.

    First line is always ``"TOP-WORDS"``; each word returned by
    ``wordfreq.top_words(text, n)`` contributes one line
    ``f"{word}: {count}"``. With no words (empty/separator-only text or
    ``n <= 0``) the result is exactly ``"TOP-WORDS"``.
    """
    lines = ["TOP-WORDS"]
    for word, count in top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
