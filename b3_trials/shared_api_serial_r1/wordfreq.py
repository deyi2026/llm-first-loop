"""wordfreq: word frequency extraction (upstream module).

Words are consecutive sequences of ASCII letters only (a-z, A-Z);
digits, punctuation and whitespace all act as separators.
Counting is case-insensitive (casefold) and returned words are lowercase,
sorted by descending count, then ascending alphabetical order on ties.
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return at most n (word, count) pairs extracted from *text*.

    - Words are consecutive sequences of ASCII letters (a-z, A-Z);
      digits, punctuation and whitespace are separators.
    - Counting is case-insensitive via casefold; returned words are lowercase.
    - Sorted by descending count; ties broken by ascending alphabetical order.
    - Returns [] when n <= 0 or when *text* is empty / all separators.
    """
    if n <= 0:
        return []
    if not text:
        return []
    tokens = _WORD_RE.findall(text)
    if not tokens:
        return []
    counts: dict[str, int] = {}
    for token in tokens:
        word = token.casefold()
        counts[word] = counts.get(word, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:n]
