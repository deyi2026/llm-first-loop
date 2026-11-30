from __future__ import annotations

import pytest

from llm_loop.tools.review_batch_plan import (
    plan_review_batches,
    review_coverage_complete,
    review_material_budget,
)


def test_budget_uses_single_stream_not_outer_review_deadline() -> None:
    assert review_material_budget(
        stream_seconds=600, chars_per_second=100, wrapper_chars=2000,
    ) == 40_000


@pytest.mark.parametrize("seconds, rate, wrapper, utilization", [
    (0, 100, 0, 0.7),
    (600, 0, 0, 0.7),
    (600, 100, -1, 0.7),
    (600, 100, 50_000, 0.7),
    (600, 100, 0, 2),
])
def test_invalid_budget_fails_closed(
    seconds: float, rate: float, wrapper: int, utilization: float,
) -> None:
    with pytest.raises(ValueError):
        review_material_budget(
            stream_seconds=seconds, chars_per_second=rate,
            wrapper_chars=wrapper, utilization=utilization,
        )


def test_large_review_complete_and_deterministic() -> None:
    sections = [(f"src/module{i // 3}/file{i}.py", 7500) for i in range(28)]
    assert sum(size for _, size in sections) == 210_000
    batches = plan_review_batches(sections, ceiling_chars=40_000, max_batches=12)
    assert len(batches) == 6
    assert sum(batch.material_chars for batch in batches) == 210_000
    assert all(batch.material_chars <= 40_000 for batch in batches)
    assert batches == plan_review_batches(
        list(reversed(sections)), ceiling_chars=40_000, max_batches=12,
    )
    assert review_coverage_complete([p for p, _ in sections], [b.paths for b in batches])
    assert not review_coverage_complete([p for p, _ in sections], [b.paths for b in batches[:-1]])


def test_same_path_sections_are_never_split() -> None:
    sections = [("src/a.py", 20_000), ("src/b.py", 10_000), ("src/a.py", 20_000)]
    batches = plan_review_batches(sections, ceiling_chars=40_000, max_batches=3)
    assert [(b.paths, b.material_chars) for b in batches] == [
        (("src/a.py",), 40_000), (("src/b.py",), 10_000),
    ]


@pytest.mark.parametrize("sections, ceiling, count", [
    ([], 40_000, 12),
    ([("a", 40_001)], 40_000, 12),
    ([("a", 25_000), ("a", 25_000)], 40_000, 12),
    ([("a", 40_000), ("b", 40_000)], 40_000, 1),
    ([("a", 1)], 0, 12),
    ([("", 1)], 40_000, 12),
    ([("a", -1)], 40_000, 12),
])
def test_infeasible_plan_never_returns_partial_coverage(
    sections: list[tuple[str, int]], ceiling: int, count: int,
) -> None:
    with pytest.raises(ValueError):
        plan_review_batches(sections, ceiling_chars=ceiling, max_batches=count)


@pytest.mark.parametrize("batches", [[], [["a"]], [["a", "b", "c"]], [["a"], ["a", "b"]], [["a", "a", "b"]], [[], ["a", "b"]]])
def test_coverage_rejects_missing_unknown_duplicate_or_empty_batches(batches: list[list[str]]) -> None:
    assert not review_coverage_complete(["a", "b"], batches)
