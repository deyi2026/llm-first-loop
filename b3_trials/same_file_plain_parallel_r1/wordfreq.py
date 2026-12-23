"""Minimal ASCII word-frequency utilities.

A word is a maximal run of ASCII letters (a-z, A-Z). Digits, punctuation
and whitespace all act as separators. Counting is case-insensitive via
casefold; results are lowercase.
"""

import re

_WORD = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent ASCII-letter words in ``text``.

    Rules:
    - only maximal runs of ASCII letters count as words; digits,
      punctuation and whitespace act as separators;
    - matching is case-insensitive: occurrences are folded with
      ``casefold`` and returned lowercase;
    - ordering is by descending count, ties broken by ascending word;
    - ``n <= 0`` or empty / separator-only ``text`` yields ``[]``.
    """
    if n <= 0 or not text:
        return []
    counts: dict[str, int] = {}
    for chunk in _WORD.findall(text):
        word = chunk.casefold()
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:n]
