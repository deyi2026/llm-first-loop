"""Deterministic text report built on top of the ``wordfreq`` module.

The rendered format is part of the public contract and is unchanged
from the first deliverable: the first line is always ``TOP-WORDS`` and
every further line is ``f"{word}: {count}"`` for one entry of
``top_words(text, n)``, joined with ``"\\n"`` and without a trailing
newline.

Boundary hardening (second pass): all input boundary rules -- very
long text streamed, Unicode mixed in safely, huge ``n`` capped by the
vocabulary, falsy ``text`` yielding the bare header, and ``TypeError``
for truthy non-str ``text`` / non-integer ``n`` -- are inherited by
delegating to :func:`wordfreq.top_words`.
"""

from __future__ import annotations

from wordfreq import top_words

__all__ = ["build_report"]

_HEADER = "TOP-WORDS"


def _format_entry(word: str, count: int) -> str:
    """Render one ranked entry as the contracted ``word: count`` line."""
    return f"{word}: {count}"


def build_report(text: str, n: int = 5) -> str:
    """Render the top ``n`` words of ``text`` as a deterministic report.

    The first line is always ``TOP-WORDS``; each subsequent line is
    ``f"{word}: {count}"`` for one entry from ``top_words(text, n)``.
    A text without words (or ``n <= 0``) yields just ``TOP-WORDS``.
    The report is built with ``"\\n".join`` and has no trailing newline.

    Boundary handling is delegated to :func:`wordfreq.top_words`, so
    arbitrarily long texts are streamed, Unicode mixes in safely, huge
    ``n`` is capped by the vocabulary size, and invalid argument types
    raise ``TypeError``.
    """
    lines = [_HEADER]
    lines.extend(_format_entry(word, count) for word, count in top_words(text, n))
    return "\n".join(lines)
