"""Upstream module: ASCII-letter word frequency counting.

Contract (shared with downstream report.py):
- Only contiguous ASCII letter sequences (a-z, A-Z) count as one word;
  digits, punctuation and whitespace are all separators.
- Case-insensitive: counts are merged via casefold; returned words are lowercase.
- Sorted by descending count; ties broken by ascending alphabetical order.
- n <= 0 or empty/separator-only text -> [].
"""

import re

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the n most frequent ASCII-letter words of *text*.

    Words are contiguous runs of ASCII letters (a-z, A-Z). Any other
    character (digit, punctuation, whitespace, non-ASCII letter) acts as a
    separator. Matching is case-insensitive via casefold and results are
    lowercase. Ordering: count descending, then alphabetical ascending.
    Returns [] when n <= 0 or no words are found.
    """
    if n <= 0:
        return []
    if not text:
        return []

    counts: dict[str, int] = {}
    for match in _WORD_RE.finditer(text):
        word = match.group(0).casefold()
        counts[word] = counts.get(word, 0) + 1
    if not counts:
        return []

    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:n]
