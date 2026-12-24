"""Word frequency counting (upstream module).

Tokenization rules:
- Only contiguous ASCII letter sequences (a-z, A-Z) form a word.
- Digits, punctuation, whitespace and every non-ASCII character act as
  separators.
- Counting is case-insensitive: each word is normalized with str.casefold,
  so results are returned lowercase.

Ordering: by count descending; ties broken by ascending alphabetical order.
"""

from __future__ import annotations

import re
from collections import Counter

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return at most ``n`` ``(word, count)`` pairs extracted from ``text``.

    - ``n <= 0`` or an empty / all-separator ``text`` yields ``[]``.
    - Words are casefolded before counting (case-insensitive; lowercase out).
    - Sorted by descending count, then ascending word: fully deterministic.
    """
    if n <= 0 or not text:
        return []

    counts = Counter(match.casefold() for match in _WORD_RE.findall(text))
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:n]
