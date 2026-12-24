"""Deterministic TOP-WORDS report (downstream module).

This module genuinely imports wordfreq and calls wordfreq.top_words;
it contains no local re-implementation of the counting logic.
"""

from __future__ import annotations

try:  # package-relative import: agent_b is a package
    from . import wordfreq
except ImportError:  # fallback: executed with agent_b/ itself on sys.path
    import wordfreq

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Return a deterministic multi-line report.

    First line is always the fixed header "TOP-WORDS"; each following
    line is ``f"{word}: {count}"`` for one word coming from
    ``wordfreq.top_words``. With no words (or ``n <= 0``) the report is
    exactly the header. Built with ``"\\n".join``; never ends with a
    newline.
    """
    lines = [_HEADER]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
