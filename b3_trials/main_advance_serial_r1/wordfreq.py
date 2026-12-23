"""Upstream module: ASCII word frequency counting.

Contract:
- A word is a maximal consecutive run of ASCII letters (a-z, A-Z).
- Digits, punctuation and whitespace are separators.
- Counting is case-insensitive (normalized with str.casefold); output words are lowercase.
- Sorted by count descending; ties broken by word ascending (alphabetical).
- Returns [] when n <= 0 or when the text contains no words at all.
"""


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the ``n`` most frequent words of ``text`` as (word, count) pairs.

    Ordering: count descending, then word ascending for equal counts.
    Returns an empty list for ``n <= 0`` or when no words exist in ``text``.
    """
    if n <= 0:
        return []

    counts: dict[str, int] = {}
    run: list[str] = []

    def flush_run() -> None:
        if run:
            word = "".join(run).casefold()
            counts[word] = counts.get(word, 0) + 1
            run.clear()

    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            run.append(ch)
        else:
            flush_run()
    flush_run()

    if not counts:
        return []

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]
