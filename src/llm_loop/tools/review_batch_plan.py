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
    solo_max_chars: int = 0,
) -> tuple[ReviewBatch, ...]:
    """Pack all frozen sections by path, preserving each path as one unit.

    Unlike a display-only plan, this either returns complete coverage or
    raises. Committed and working sections for the same path are aggregated
    before packing, so no path is accidentally assigned to two reviewers.
    The Host supplies validated repo-relative paths from its snapshot parser.
    Sorted paths keep neighboring modules together and the plan deterministic.
    Oversized paths (size > ceiling_chars) become a solo batch when
    ``solo_max_chars`` is set and the section fits within it (Gen501-F4,
    Owner-approved "单独组": one full file diff per Reviewer, never truncated);
    larger sections still need a real, separately validated hunk-level protocol
    and are never truncated or silently omitted here. Default ``solo_max_chars=0``
    keeps the legacy raise for callers that have not opted in.
    """
    if ceiling_chars <= 0 or max_batches <= 0:
        raise ValueError("invalid_review_batch_limits")
    if solo_max_chars < 0:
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
            # Gen501-F4（Owner 授权 18:49「超大文件采用合法完整分片或单独组」）：
            # 单文件段 ≤ solo_max_chars（360K 流式边界）→ 独立成片，材料完整
            # 不截断、单独下发给一个 Reviewer（194KB 级 host_verify_issuer.py
            # 累计 diff 即此场景）；> solo_max_chars 仍 fail-closed（hunk 级
            # 完整分片属后续支持），绝不静默截断。
            if not (solo_max_chars and size <= solo_max_chars):
                raise ValueError(f"review_batch_path_oversized:{path}")
            batches.append(ReviewBatch((path,), size))
            continue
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
