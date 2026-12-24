"""Downstream module: deterministic top-words report.

Real dependency: this module imports ``wordfreq`` and calls its
``top_words`` API; it contains no duplicated counting logic.

Public API
----------
build_report(text: str, n: int = 5) -> str

Contract
--------
- First line is always ``TOP-WORDS``.
- Then one line per word, formatted ``f"{word}: {count}"``.
- No words (or ``n <= 0``) -> exactly ``"TOP-WORDS"``.
- Deterministic: same input yields identical output; built with
  ``"\n".join`` and has no trailing newline.
"""

from __future__ import annotations

try:  # package-style import (agent_a imported as a package)
    from agent_a import wordfreq
except ImportError:  # flat fallback (agent_a/ itself is on sys.path)
    import wordfreq  # type: ignore[no-redef]

_HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build a deterministic report of the top ``n`` words in ``text``."""
    words = wordfreq.top_words(text, n)
    lines = [_HEADER]
    lines.extend(f"{word}: {count}" for word, count in words)
    return "\n".join(lines)
