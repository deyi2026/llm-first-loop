"""report: build a deterministic TOP-WORDS text report from wordfreq.top_words.

This module *really* imports wordfreq and delegates all counting/ranking
to wordfreq.top_words; it only formats the result.

Contract:
    build_report(text: str, n: int = 5) -> str

    * First line is always the fixed header "TOP-WORDS".
    * Then one line per word: f"{word}: {count}".
    * No words -> just "TOP-WORDS".
    * Deterministic: same input always yields the same output; built with
      "\\n".join and does NOT end with a trailing newline.
"""

import wordfreq

HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Format wordfreq.top_words(text, n) as a newline-joined report."""
    lines = [HEADER]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
