"""Tests for counter.Counter (same_file_serial_r1 trial)."""

import pytest

from counter import Counter


def test_default_initial_value_is_zero():
    """Case 1a: default start value is 0."""
    c = Counter()
    assert c.value() == 0


def test_custom_initial_value():
    """Case 1b: custom start value is honored."""
    c = Counter(start=10)
    assert c.value() == 10


def test_increment_default_step_returns_new_value():
    """Case 2a: increment() with default step=1 returns and stores new value."""
    c = Counter()
    assert c.increment() == 1
    assert c.value() == 1
    assert c.increment() == 2
    assert c.value() == 2


def test_increment_custom_step_returns_new_value():
    """Case 2b: increment(step=N) with custom step returns and stores new value."""
    c = Counter(start=5)
    assert c.increment(step=4) == 9
    assert c.value() == 9


def test_increment_non_positive_step_raises_valueerror():
    """Case 3: step <= 0 raises ValueError and leaves state unchanged."""
    c = Counter(start=7)
    with pytest.raises(ValueError):
        c.increment(step=0)
    with pytest.raises(ValueError):
        c.increment(step=-3)
    assert c.value() == 7


def test_reset_restores_to_specified_value():
    """Case 4: reset() restores to the given start value (default 0)."""
    c = Counter(start=5)
    c.increment(step=7)
    assert c.value() == 12
    c.reset(start=2)
    assert c.value() == 2
    c.reset()
    assert c.value() == 0


def test_instances_are_fully_isolated():
    """Case 5: two instances never affect each other's state."""
    a = Counter(start=1)
    b = Counter(start=100)
    a.increment(step=2)
    b.increment(step=50)
    assert a.value() == 3
    assert b.value() == 150
    a.reset(start=0)
    assert a.value() == 0
    assert b.value() == 150


def test_sequential_accumulation_series():
    """Case 6: continuous accumulation yields the expected series 0->1->3->7."""
    c = Counter()
    assert c.value() == 0
    assert c.increment() == 1        # 0 -> 1
    assert c.increment(step=2) == 3  # 1 -> 3
    assert c.increment(step=4) == 7  # 3 -> 7
    assert c.value() == 7
