"""wordfreq: count ASCII-letter word frequencies in a text.

A "word" is a maximal run of ASCII letters (a-z, A-Z).  Digits,
punctuation and whitespace all act as separators.  Counting is
case-insensitive: tokens are normalised with ``str.casefold`` and
always returned in lowercase.
"""

from __future__ import annotations


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent ASCII-letter words in ``text``.

    Ordering: descending by occurrence count, ties broken by ascending
    alphabetical order.  Returns ``[]`` when ``n <= 0`` or when ``text``
    contains no words at all (empty input or input made entirely of
    separators).
    """
    if not text:
        return []

    counts: dict[str, int] = {}
    letters: list[str] = []
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            letters.append(ch)
        elif letters:
            word = "".join(letters).casefold()
            counts[word] = counts.get(word, 0) + 1
            letters = []
    if letters:
        word = "".join(letters).casefold()
        counts[word] = counts.get(word, 0) + 1

    if n <= 0:
        return []
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
