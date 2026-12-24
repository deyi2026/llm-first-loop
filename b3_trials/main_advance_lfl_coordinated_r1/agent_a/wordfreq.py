"""Upstream module: ASCII word-frequency extraction.

Public API
----------
top_words(text: str, n: int) -> list[tuple[str, int]]

Contract
--------
- A word is a maximal consecutive run of ASCII letters (a-z, A-Z);
  digits, punctuation and whitespace all act as separators.
- Counting is case-insensitive: words are normalized with ``str.casefold``
  and returned in lowercase.
- Ordering: by occurrence count descending; ties broken by ascending
  alphabetical (lexicographic) order.
- ``n <= 0`` or text without any word yields an empty list.
"""

from __future__ import annotations

import re
from collections import Counter

_WORD_PATTERN = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return at most ``n`` most frequent words of ``text``.

    Words are maximal runs of ASCII letters, casefolded to lowercase.
    Ordered by count descending, then word ascending; ``[]`` when
    ``n <= 0`` or when no words are present.
    """
    if n <= 0:
        return []
    counts = Counter(
        match.group(0).casefold() for match in _WORD_PATTERN.finditer(text)
    )
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
