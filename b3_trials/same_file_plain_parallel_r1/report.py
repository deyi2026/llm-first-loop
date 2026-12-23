"""Plain-text top-words report built on top of ``wordfreq.top_words``."""

from wordfreq import top_words

HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Return a deterministic report for ``text``.

    The first line is always the literal header ``TOP-WORDS``; each counted
    word then gets exactly one line formatted ``f"{word}: {count}"``. When
    there are no words the result is just the header. Lines are joined with
    a single newline character and the output never ends with a newline, so
    identical inputs always produce byte-identical output.
    """
    words = top_words(text, n)
    lines = [HEADER]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
