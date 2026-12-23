"""ASCII-letter word frequency ranking.

A "word" is a maximal contiguous run of ASCII letters (a-z, A-Z). Every
other character -- digits, punctuation, whitespace, non-ASCII letters --
acts as a separator.
"""

from __future__ import annotations


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent words in ``text``.

    Rules:
    - Only maximal runs of ASCII letters form words; digits, punctuation
      and whitespace are separators.
    - Counting is case-insensitive (casefold); returned words are lowercase.
    - Ordering: descending count, ties broken by ascending alphabetical order.
    - ``n <= 0`` or text without any letters yields an empty list.
    """
    if n <= 0:
        return []

    counts: dict[str, int] = {}
    for word in _iter_words(text):
        counts[word] = counts.get(word, 0) + 1

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]


def _iter_words(text: str):
    """Yield lowercase words (maximal ASCII-letter runs) found in ``text``."""
    current: list[str] = []
    for char in text:
        if "a" <= char <= "z" or "A" <= char <= "Z":
            current.append(char)
        elif current:
            yield "".join(current).casefold()
            current = []
    if current:
        yield "".join(current).casefold()
