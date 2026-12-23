r"""report: build a deterministic TOP-WORDS text report.

This module *actually imports* the upstream ``wordfreq`` module and
calls its ``top_words`` API; it never re-implements the counting
logic itself.
"""

from __future__ import annotations

import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """Render the report lines for ``wordfreq.top_words(text, n)``.

    The first line is always ``"TOP-WORDS"``; each following line is
    one word formatted as ``f"{word}: {count}"``.  Output is built with
    ``"\n".join``, is fully deterministic for a given input, and carries
    no trailing newline.  When there are no words the result is exactly
    ``"TOP-WORDS"``.
    """
    pairs = wordfreq.top_words(text, n)
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in pairs)
    return "\n".join(lines)
