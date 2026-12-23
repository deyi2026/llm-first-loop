"""wordfreq -- tokenise text into ASCII-letter words and count them.

A word is a maximal consecutive run of ASCII letters (a-z, A-Z).
Digits, punctuation and whitespace all act as separators. Counting
folds case with str.casefold and every returned word is lowercase.

Ordering contract of ``top_words``: descending count first, ties
broken by ascending alphabetical order. ``n <= 0`` or an empty /
separator-only text yields an empty list.
"""

from __future__ import annotations


def _is_ascii_letter(ch: str) -> bool:
    """True only for a-zA-Z; digits/punctuation/whitespace are separators."""
    return "a" <= ch <= "z" or "A" <= ch <= "Z"


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return up to ``n`` (word, count) pairs from ``text``.

    - words are maximal ASCII-letter runs, casefolded before counting
    - sorted by count descending, then word ascending (alphabetical)
    - empty list when ``n <= 0`` or no words are present
    """
    if n <= 0:
        return []

    counts: dict[str, int] = {}
    run: list[str] = []
    for ch in text:
        if _is_ascii_letter(ch):
            run.append(ch)
            continue
        if run:
            word = "".join(run).casefold()
            counts[word] = counts.get(word, 0) + 1
            run = []
    if run:
        word = "".join(run).casefold()
        counts[word] = counts.get(word, 0) + 1

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
