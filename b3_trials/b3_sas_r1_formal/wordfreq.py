"""wordfreq: word-frequency counting over ASCII-letter runs.

Upstream module of the b3_sas_r1_formal trial pair.

A "word" is a maximal contiguous run of ASCII letters (a-z, A-Z).
Digits, punctuation and whitespace are separators; so is every
non-ASCII character.  Counting is case-insensitive via
``str.casefold()`` and returned words are lowercase.
"""

import re
from collections import Counter

__all__ = ["top_words"]

# Only a-z / A-Z form words; everything else separates them.
_ASCII_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent words of ``text``.

    Semantics (frozen spec):
      * Words are maximal contiguous runs of ASCII letters (a-z, A-Z);
        digits, punctuation and whitespace all act as separators.
      * Counting is case-insensitive (``casefold``); returned words
        are lowercase.
      * Ordering: by descending count, ties in ascending alphabetical
        order.
      * ``n <= 0`` or empty / all-separator ``text`` returns ``[]``.
    """
    if n <= 0:
        return []
    counts = Counter(word.casefold() for word in _ASCII_WORD_RE.findall(text))
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:n]
