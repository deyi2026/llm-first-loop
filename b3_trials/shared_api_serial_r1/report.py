r"""report: deterministic text report built on wordfreq (downstream module).

This module really imports wordfreq and calls its top_words API.
Layout is fixed: first line is "TOP-WORDS", then one line per word
formatted as f"{word}: {count}". Output is deterministic for a given
input, built with "\n".join, and has no trailing newline.
"""

from __future__ import annotations

from wordfreq import top_words

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build the TOP-WORDS report from *text* using at most *n* words."""
    pairs = top_words(text, n)
    lines = [_HEADER]
    for word, count in pairs:
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
