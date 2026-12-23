"""Deterministic top-words report rendered from the wordfreq module.

report.py is the downstream module: it imports wordfreq and really calls
its ``top_words`` API to obtain the ranked words.
"""

import wordfreq


def build_report(text: str, n: int = 5) -> str:
    """Build a deterministic report for ``text``.

    The first line is always ``TOP-WORDS``. Each ranked word then occupies
    its own line formatted as ``f"{word}: {count}"``. When there are no
    words (or ``n <= 0``) the report is exactly ``TOP-WORDS``. The result is
    assembled with a single ``"\\n".join`` and never ends with a newline.
    """
    lines = ["TOP-WORDS"]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
