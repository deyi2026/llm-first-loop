"""Downstream module: renders a deterministic top-words report.

Contract (shared with upstream wordfreq.py):
- This module really imports ``wordfreq`` and calls its ``top_words``.
- build_report(text, n=5) -> str:
    * first line is always "TOP-WORDS"
    * then one line per word: f"{word}: {count}"
    * no words (empty/separator-only text or n <= 0) -> just "TOP-WORDS"
- Output is deterministic (same input -> same output), built with
  "\n".join(...) and never ends with a newline.
"""

import wordfreq

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build the TOP-WORDS report for *text* using wordfreq.top_words.

    Delegates word counting/ordering entirely to the upstream API so that
    report output and direct top_words results stay in lockstep.
    """
    lines = [_HEADER]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
