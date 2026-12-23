"""wordfreq: count ASCII-letter words in text (Agent B, shared_api trial).

Contract:
    top_words(text: str, n: int) -> list[tuple[str, int]]

    * A word is a maximal consecutive run of ASCII letters (a-z, A-Z);
      digits, punctuation and whitespace all act as separators.
    * Case-insensitive: words are counted after casefold() and are
      returned in lowercase.
    * Result is sorted by occurrence count descending; ties are broken
      by word ascending (alphabetical).
    * n <= 0 or an empty / all-separator text yields [].
"""


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """Return the top-n most frequent ASCII words in *text* (see module doc)."""
    if n <= 0:
        return []
    counts: dict[str, int] = {}
    for word in _ascii_words(text):
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:n]


def _ascii_words(text: str) -> list[str]:
    """Split *text* on anything that is not an ASCII letter; casefold each word."""
    words: list[str] = []
    buf: list[str] = []
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            buf.append(ch)
        elif buf:
            words.append("".join(buf).casefold())
            buf = []
    if buf:
        words.append("".join(buf).casefold())
    return words
