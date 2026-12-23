"""Downstream module: deterministic TOP-WORDS report.

This module performs a real cross-module call: it imports the upstream
wordfreq module and invokes wordfreq.top_words() to build its output.
"""

from __future__ import annotations

import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """Render the top-words report for text as plain lines.

    The first line is always "TOP-WORDS"; every following line is one
    "word: count" entry of the upstream ranking. Output is deterministic
    (same input, same output): lines are joined with newlines and there is
    no trailing newline. With no words (empty or separator-only text, or
    n <= 0) the report is exactly "TOP-WORDS".
    """
    top = wordfreq.top_words(text, n)
    lines = ["TOP-WORDS"]
    lines.extend(f"{word}: {count}" for word, count in top)
    return "\n".join(lines)
