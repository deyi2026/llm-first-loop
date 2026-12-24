"""ASCII word frequency counting (upstream module).

Contract:
- A word is a maximal contiguous run of ASCII letters (a-z, A-Z).
- Digits, punctuation and whitespace act only as separators.
- Counting is case-insensitive: characters are normalized with
  casefold and returned words are lowercase.
- Ordering: descending count first, ties broken by ascending word.
- top_words(text, n) returns [] when n <= 0 or when text is empty
  / contains no ASCII-letter runs.
"""

from __future__ import annotations


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the n most frequent ASCII-letter words in ``text``.

    Words are lowercased runs of ASCII letters; results are ordered by
    descending count and then ascending word. Empty/separator-only text
    or ``n <= 0`` yields ``[]``.
    """
    if n <= 0:
        return []
    if not text:
        return []

    words: list[str] = []
    current: list[str] = []
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            current.append(ch.casefold())
        elif current:
            words.append("".join(current))
            current.clear()
    if current:
        words.append("".join(current))

    counts: dict[str, int] = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
