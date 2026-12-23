"""Upstream module: ASCII-only word frequency counting.

Contract:
- A word is a maximal contiguous run of ASCII letters (a-z, A-Z).
- Digits, punctuation and whitespace are separators only.
- Counting is case-insensitive via casefold; returned words are lowercase.
- Ordering: by descending count, ties broken by ascending word.
- n <= 0 or no words at all -> [].
"""

import re

_WORD = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent words of ``text``.

    Words are maximal runs of ASCII letters, normalized with casefold.
    Sorted by count descending, then alphabetically ascending. Returns
    ``[]`` for ``n <= 0`` or when ``text`` contains no words.
    """
    if n <= 0:
        return []
    counts: dict[str, int] = {}
    for token in _WORD.findall(text or ""):
        word = token.casefold()
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
