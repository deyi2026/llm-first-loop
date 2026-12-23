"""Word frequency counting over plain text.

Contract (unchanged from the first deliverable)
-----------------------------------------------
A word is a maximal run of ASCII letters (a-z, A-Z). Digits, punctuation
and whitespace are all separators. Counting is case-insensitive: keys are
casefolded and reported lowercase.

Boundary hardening (second pass)
--------------------------------
- Long inputs: tokens are streamed via ``re.finditer``, so the full
  token list is never materialised at once.
- Unicode mixing: every non-ASCII character acts as a separator, so
  mixed-script input can never crash the counter (``"café"`` counts
  as ``caf``).
- Huge ``n``: values beyond the vocabulary size return every ranked
  word; ``n <= 0`` returns ``[]``.
- Type errors: falsy ``text`` (``""``, ``None``) returns ``[]``; a
  truthy non-``str`` ``text`` or a non-integer ``n`` raises
  ``TypeError`` with an explicit message instead of an opaque error
  deep inside ``re`` or slice handling.
"""

from __future__ import annotations

import operator
import re

_WORD_RE: re.Pattern[str] = re.compile(r"[A-Za-z]+")


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return up to ``n`` most frequent words in ``text``.

    Rules (API contract, unchanged):
    - Only maximal runs of ASCII letters count as words.
    - Case-insensitive: counted via ``casefold``, returned lowercase.
    - Sorted by descending count; ties broken by ascending word order.
    - ``n <= 0`` or a text without any word yields ``[]``.

    Boundary handling:
    - ``text`` may be arbitrarily long; matches are streamed one by one.
    - Unicode characters are separators, so mixed-script input is safe:
      ``"café naïve"`` counts ``caf``, ``na`` and ``ve``.
    - ``n`` larger than the vocabulary simply returns all ranked words.
    - Falsy ``text`` (including ``None``) yields ``[]``; truthy non-str
      ``text`` or non-integer ``n`` raises ``TypeError``.
    """
    try:
        n = operator.index(n)
    except TypeError:
        raise TypeError(
            f"n must be an integer, got {type(n).__name__}"
        ) from None
    if n <= 0 or not text:
        return []
    if not isinstance(text, str):
        raise TypeError(f"text must be a str, got {type(text).__name__}")
    counts: dict[str, int] = {}
    for match in _WORD_RE.finditer(text):
        key = match.group().casefold()
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return []
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
