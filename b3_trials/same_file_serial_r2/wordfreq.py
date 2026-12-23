"""Word frequency counting over ASCII-letter words.

Upstream module contract (B3 trial same_file/serial/repeat2):
- A word is a maximal run of ASCII letters (a-z, A-Z).
- Digits, punctuation and whitespace are all separators.
- Matching is case-insensitive: counts are normalized with
  ``str.casefold`` and returned words are lowercase.
- Ordering: descending count, ties broken by ascending word.
- ``n <= 0`` or text without any word -> ``[]``.
"""

import re
from collections import Counter

_WORD_RE = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return up to ``n`` most frequent words of ``text``.

    Words are maximal runs of ASCII letters, counted case-insensitively
    and returned lowercase. Sorting is by descending count, then
    ascending word for equal counts. Returns an empty list when
    ``n <= 0`` or when ``text`` contains no words at all.
    """
    if n <= 0:
        return []
    if not text:
        return []
    counts = Counter(word.casefold() for word in _WORD_RE.findall(text))
    if not counts:
        return []
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered[:n]
