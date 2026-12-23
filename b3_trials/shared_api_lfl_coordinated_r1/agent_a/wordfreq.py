"""Upstream module: word-frequency extraction over plain text.

Contract for top_words(text, n):
- A "word" is a maximal consecutive run of ASCII letters (a-z, A-Z).
- Digits, punctuation, and whitespace are separators, never word characters.
- Counting is case-insensitive via str.casefold(); returned words are lowercase.
- Ordering: count descending first; ties broken by word ascending (alphabetical).
- Returns [] when n <= 0, when text is empty, or when text contains no words.
"""

from __future__ import annotations

from collections import Counter


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the top n words of text as (word, count) tuples.

    See the module docstring for the full contract.
    """
    if n <= 0 or not text:
        return []

    words: list[str] = []
    current: list[str] = []
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            current.append(ch)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))

    counts = Counter(word.casefold() for word in words)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
