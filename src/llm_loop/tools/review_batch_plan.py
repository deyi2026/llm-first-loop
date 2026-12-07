"""Pure planning helpers for bounded, complete Host review batches.

This module never issues a qualification. The Host must freeze the full
candidate, verify each batch against its own bytes and current policy, review
cross-batch dependencies, and atomically consume the complete set. A plan is
not a receipt, and partial coverage must never authorize a full operation.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewBatch:
    paths: tuple[str, ...]
    material_chars: int


def review_material_budget(
    *, stream_seconds: float, chars_per_second: float, wrapper_chars: int,
    utilization: float = 0.7,
) -> int:
    """Conservative initial estimate, bounded by the *single* stream deadline.

    The caller supplies measured/model-specific estimates and actual wrapper
    size. Character counts are a planning proxy, not a provider token limit;
    the Host must still check the complete prompt against its input cap.
    """
    if not (stream_seconds > 0 and chars_per_second > 0 and 0 < utilization <= 1):
        raise ValueError("invalid_review_stream_budget")
    if wrapper_chars < 0:
        raise ValueError("invalid_review_wrapper_size")
    budget = int(stream_seconds * chars_per_second * utilization) - wrapper_chars
    if budget <= 0:
        raise ValueError("review_wrapper_exceeds_stream_budget")
    return budget


def plan_review_batches(
    sections: Sequence[tuple[str, int]], *, ceiling_chars: int, max_batches: int,
) -> tuple[ReviewBatch, ...]:
    """Pack all frozen sections by path, preserving each path as one unit.

    Unlike a display-only plan, this either returns complete coverage or
    raises. Committed and working sections for the same path are aggregated
    before packing, so no path is accidentally assigned to two reviewers.
    The Host supplies validated repo-relative paths from its snapshot parser.
    Sorted paths keep neighboring modules together and the plan deterministic.
    Oversized paths need a real, separately validated hunk-level protocol;
    they are never truncated or silently omitted here.
    """
    if ceiling_chars <= 0 or max_batches <= 0:
        raise ValueError("invalid_review_batch_limits")
    sizes: dict[str, int] = {}
    for path, size in sections:
        if not path or size < 0:
            raise ValueError("invalid_review_section")
        sizes[path] = sizes.get(path, 0) + size
    if not sizes:
        raise ValueError("empty_review_batch_plan")
    batches: list[ReviewBatch] = []
    paths: list[str] = []
    used = 0
    for path, size in sorted(sizes.items()):
        if size > ceiling_chars:
            raise ValueError(f"review_batch_path_oversized:{path}")
        if paths and used + size > ceiling_chars:
            batches.append(ReviewBatch(tuple(paths), used))
            paths, used = [], 0
        paths.append(path)
        used += size
    if paths:
        batches.append(ReviewBatch(tuple(paths), used))
    if len(batches) > max_batches:
        raise ValueError("review_batch_count_exceeded")
    return tuple(batches)


def review_coverage_complete(
    required_paths: Sequence[str], verified_batches: Sequence[Sequence[str]],
) -> bool:
    """Check exact, non-overlapping coverage of already Host-verified batches.

    This checks coverage only, never the validity of a review receipt. The
    caller must reject stale bytes, untrusted receipts, policy/model mismatch,
    and missing cross-module review before invoking the authorization path.
    """
    required = set(required_paths)
    covered: set[str] = set()
    if not required or not verified_batches:
        return False
    for paths in verified_batches:
        batch = set(paths)
        if not batch or len(batch) != len(paths) or covered.intersection(batch):
            return False
        if not batch.issubset(required):
            return False
        covered.update(batch)
    return covered == required


def plan_full_test_pairs(
    sections: Sequence[tuple[str, int]], *, ceiling_chars: int, max_groups: int = 6,
) -> tuple[ReviewBatch, ...]:
    """Review every pair of bounded groups, including their actual code.

    No separate per-group reviews are needed: each group appears in a pair.
    All pair receipts are required, not merely union-of-paths coverage. This
    checks pairwise cross-group dependencies, not arbitrary multiway behavior.
    Oversized files or too many groups fail closed rather than dropping pairs.
    """
    from itertools import combinations

    groups = plan_review_batches(sections, ceiling_chars=ceiling_chars // 2,
                                 max_batches=max_groups)
    if len(groups) < 3:
        raise ValueError("full_test_joint_not_required")
    return tuple(
        ReviewBatch(tuple(sorted(a.paths + b.paths)), a.material_chars + b.material_chars)
        for a, b in combinations(groups, 2)
    )


def plan_full_test_dependency_edges(
    sections: Sequence[tuple[str, int]],
    *,
    dependency_edges: Sequence[tuple[str, str]],
    ceiling_chars: int,
    max_groups: int = 6,
) -> tuple[ReviewBatch, ...]:
    """Cross-group units only along real dependency edges (design §6.3).

    Deterministic dependency-driven replacement for the O(n²) all-pairs plan:
    each edge that crosses a group boundary yields exactly one ordered pair
    unit; an edge inside one group is already covered by that group's own
    review unit. Duplicate edges collapse. Edges referencing unknown paths
    fail closed instead of being silently dropped. Groups remain the ordinary
    bounded batches; fewer than three groups keeps the existing contract:
    cross-group pairing is not required and the caller's global integration
    unit still covers cross-batch dependencies. Pairs are sorted by group
    index for a stable plan identity. A plan is still not a receipt.
    """
    groups = plan_review_batches(
        sections, ceiling_chars=ceiling_chars // 2, max_batches=max_groups,
    )
    if len(groups) < 3:
        raise ValueError("full_test_joint_not_required")
    group_of: dict[str, int] = {}
    for gi, group in enumerate(groups):
        for name in group.paths:
            if name in group_of:
                raise ValueError(f"review_batch_duplicate_path:{name}")
            group_of[name] = gi
    cross_units: set[tuple[int, int]] = set()
    for a, b in dependency_edges:
        for path in (a, b):
            if path not in group_of:
                raise ValueError(f"dependency_edge_unknown_path:{path}")
        ga, gb = group_of[a], group_of[b]
        if ga != gb:
            cross_units.add((min(ga, gb), max(ga, gb)))
    return tuple(
        ReviewBatch(
            tuple(sorted(groups[x].paths + groups[y].paths)),
            groups[x].material_chars + groups[y].material_chars,
        )
        for x, y in sorted(cross_units)
    )
