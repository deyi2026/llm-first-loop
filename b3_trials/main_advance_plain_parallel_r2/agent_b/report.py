"""Deterministic report builder (downstream module).

Really imports the upstream wordfreq module via the full package path and
calls its top_words() API -- no stubbing, no duplicated logic -- so the
cross-module contract is exercised for real on every call.
"""

from b3_trials.main_advance_plain_parallel_r2.agent_b.wordfreq import top_words

HEADER = "TOP-WORDS"


def build_report(text: str, n: int = 5) -> str:
    """Build the deterministic TOP-WORDS report for ``text``.

    First line is always "TOP-WORDS"; each following line is one word in the
    form f"{word}: {count}" (word/count coming from a real top_words call).
    When there are no words the report is just "TOP-WORDS". The output is
    constructed with a newline-join and carries no trailing newline.
    """
    lines = [HEADER]
    lines.extend(f"{word}: {count}" for word, count in top_words(text, n))
    return "\n".join(lines)
