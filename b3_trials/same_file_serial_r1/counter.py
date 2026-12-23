"""Simple counter module.

Provides :class:`Counter`, a small accumulator with per-instance
state isolation and positive-step increment semantics.
"""


class Counter:
    """Accumulate integer steps; each instance owns fully isolated state."""

    def __init__(self, start: int = 0):
        """Initialize the counter with ``start`` (default 0)."""
        self._value = start

    def increment(self, step: int = 1) -> int:
        """Add ``step`` to the current value and return the new value.

        Raises:
            ValueError: if ``step`` is not a positive integer (step <= 0).
        """
        if step <= 0:
            raise ValueError(
                f"step must be a positive integer, got {step!r}"
            )
        self._value += step
        return self._value

    def value(self) -> int:
        """Return the current value."""
        return self._value

    def reset(self, start: int = 0) -> None:
        """Reset the counter to ``start`` (default 0)."""
        self._value = start
