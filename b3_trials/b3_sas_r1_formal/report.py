"""report: deterministic TOP-WORDS text report.

Downstream module of the b3_sas_r1_formal trial pair.  It imports the
upstream ``wordfreq`` module and delegates all counting to its
``top_words`` API, so the report and a direct API call always agree.
"""

import wordfreq

__all__ = ["build_report"]

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build the TOP-WORDS report for ``text`` with at most ``n`` words.

    The first line is always ``"TOP-WORDS"``; every following line is
    ``f"{word}: {count}"`` for one word produced by
    ``wordfreq.top_words(text, n)``.  When there are no words the
    result is exactly ``"TOP-WORDS"``.  Output is deterministic for a
    given input and never ends with a newline.
    """
    lines = [_HEADER]
    for word, count in wordfreq.top_words(text, n):
        lines.append(f"{word}: {count}")
    return "\n".join(lines)
