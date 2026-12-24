"""ASCII-letter word frequency counting (upstream module).

Contract:
- A word is a maximal run of ASCII letters (a-z, A-Z).
- Digits, punctuation and whitespace are separators only.
- Counting is case-insensitive via casefold(); returned words are lowercase.
- Ordered by count descending; frequency ties broken by alphabetical ascending.
- n <= 0, or empty / separator-only text -> empty list.
"""

from typing import List, Tuple

_ASCII_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def top_words(text: str, n: int) -> List[Tuple[str, int]]:
    """Return at most ``n`` most frequent ASCII-letter words in ``text``.

    Deterministic for identical inputs: sorted by count descending, then
    alphabetically ascending for ties. Returns [] when ``n <= 0`` or when
    ``text`` is empty / contains no ASCII-letter runs.
    """
    if n <= 0:
        return []

    counts = {}
    for word in _iter_lowercased_words(text):
        counts[word] = counts.get(word, 0) + 1

    if not counts:
        return []

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]


def _iter_lowercased_words(text: str):
    """Yield lowercase words: maximal runs of ASCII letters in ``text``."""
    buffer = []
    for char in text:
        if char in _ASCII_LETTERS:
            buffer.append(char.casefold())
        elif buffer:
            yield "".join(buffer)
            buffer = []
    if buffer:
        yield "".join(buffer)
