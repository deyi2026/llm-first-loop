"""V13 narrow re-review verdict ledger (candidate; not wired into any gate).

Persists one independently verified ``NarrowRereviewVerdict`` (see
``llm_loop.tools.review_continuation``) as an append-only review-obligations
ledger row, so a later formal ``lane_update(verify_ref=...)`` /
``merge_review_start`` admission can re-check the recovered narrow verdict
instead of re-running the full review. DESIGN-20261206-LFL-V13 §6.4.

Boundaries (this module is a candidate and grants nothing):
- it imports only the existing durable append primitive from merge_queue
  (O_NOFOLLOW + owner/nlink checks + cross-process flock + fsync) exactly as
  host_verify_issuer already does; it never modifies that file;
- rows follow the established ``_obligation_row`` schema plus explicit
  ``narrow_*`` binding fields; nothing is rewritten in place;
- a torn/corrupt ledger line fails closed on read and can never prove
  acceptability; the last matching row wins (append-only semantics);
- no signing, no dispatch, no gate bypass: formal consumption still requires
  the ordinary trusted admission path (V13 §13.1).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from llm_loop.introspection.merge_queue import _append_verify_receipt_row
from llm_loop.timekeeping import system_local_now
from llm_loop.tools.review_continuation import (
    NarrowRereviewerBinding,
    NarrowRereviewVerdict,
    verify_narrow_rereview_verdict,
)

#: Row states mirror the obligation ledger vocabulary.
NARROW_ROW_STATES = ("pass", "revise", "block")

_ROW_BASE_KEYS = (
    "child_id",
    "lane_id",
    "base",
    "head",
    "branch",
    "worktree",
    "parent",
    "model",
    "diff_sha256",
    "state",
    "receipt_ref",
    "detail",
    "recorded_at",
)
_ROW_NARROW_KEYS = (
    "narrow_tree_sha256",
    "narrow_policy_version",
    "narrow_rereview_units",
    "narrow_reused_units",
    "narrow_identity_sha256",
)


class NarrowRereviewLedgerError(ValueError):
    """A verified verdict is required before any row may be built."""


def _narrow_identity_sha256(binding: NarrowRereviewerBinding) -> str:
    payload = {
        "lane_id": str(binding.lane_id or ""),
        "head_sha": str(binding.head_sha or ""),
        "tree_sha256": str(binding.tree_sha256 or ""),
        "rereview_units": sorted(str(u) for u in binding.rereview_units),
        "policy_version": str(binding.policy_version or ""),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _aggregate_state(verdict: NarrowRereviewVerdict) -> str:
    if verdict.p0_count > 0 or any(
        outcome == "block" for outcome in verdict.unit_verdicts.values()
    ):
        return "block"
    if verdict.p1_count > 0 or any(
        outcome == "revise" for outcome in verdict.unit_verdicts.values()
    ):
        return "revise"
    return "pass"


def build_narrow_rereview_row(
    *,
    verdict: NarrowRereviewVerdict,
    binding: NarrowRereviewerBinding,
    parent_child_id: str,
    base_sha: str,
    branch: str,
    worktree: str,
    model: str,
    diff_sha256: str,
    reuse_units: tuple[str, ...] = (),
    plan_id: str = "",
    receipt_ref: str = "",
    detail: str = "",
) -> dict[str, Any]:
    """Build one obligation-ledger row for a verified narrow re-review.

    Fail-closed: the verdict must pass ``verify_narrow_rereview_verdict``
    against the binding first; an unreconciled verdict builds no row.
    """
    ok, reasons = verify_narrow_rereview_verdict(binding, verdict)
    if not ok:
        raise NarrowRereviewLedgerError("narrow_rereview_verdict_unreconciled:" + ",".join(reasons))
    parent = str(parent_child_id or "").strip()
    stem = parent or str(binding.lane_id or "")
    child_id = f"narrow:{stem}:{str(binding.head_sha)[:12]}"
    row: dict[str, Any] = {
        "child_id": child_id,
        "lane_id": str(binding.lane_id or ""),
        "base": str(base_sha or ""),
        "head": str(binding.head_sha or ""),
        "branch": str(branch or ""),
        "worktree": str(worktree or ""),
        "parent": parent,
        "model": str(model or ""),
        "diff_sha256": str(diff_sha256 or ""),
        "state": _aggregate_state(verdict),
        "receipt_ref": str(receipt_ref or ""),
        "detail": str(detail or ""),
        "recorded_at": system_local_now().isoformat(timespec="seconds"),
        "narrow_tree_sha256": str(binding.tree_sha256 or ""),
        "narrow_policy_version": str(binding.policy_version or ""),
        "narrow_rereview_units": sorted(str(u) for u in verdict.unit_verdicts),
        "narrow_reused_units": sorted(str(u) for u in reuse_units),
        "narrow_identity_sha256": _narrow_identity_sha256(binding),
        "narrow_unit_verdicts": {str(k): str(v) for k, v in verdict.unit_verdicts.items()},
        "narrow_p0_count": int(verdict.p0_count),
        "narrow_p1_count": int(verdict.p1_count),
    }
    if plan_id:
        row["plan_id"] = str(plan_id)
    return row


def append_narrow_rereview_row(path: str | Path, row: dict[str, Any]) -> bool:
    """Append one row durably; False on any refusal (fail closed).

    Reuses the established owner-controlled append primitive so no new
    filesystem write surface is introduced. Minimal shape is enforced here
    again: a row without its identity keys must never reach the ledger.
    """
    for key in ("child_id", "lane_id", "head", "state"):
        value = row.get(key)
        if not isinstance(value, str) or not value:
            return False
    if row.get("state") not in NARROW_ROW_STATES:
        return False
    try:
        _append_verify_receipt_row(Path(path), dict(row))
    except OSError:
        return False
    return True


def load_narrow_rereview_rows(
    path: str | Path,
) -> tuple[list[dict[str, Any]], str | None]:
    """Read all rows; a torn line poisons the tail (fail closed).

    Returns ``(rows, error)``. ``error`` is None only when every physical
    line parsed as a JSON object; callers must treat a non-None error as
    "this ledger cannot prove anything".
    """
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], None
    except OSError as exc:
        return [], f"ledger_unreadable:{type(exc).__name__}"
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError):
            return rows, f"ledger_corrupt_line:{number}"
        if not isinstance(entry, dict):
            return rows, f"ledger_corrupt_line:{number}"
        rows.append(entry)
    return rows, None


def narrow_rereview_acceptable(
    rows: list[dict[str, Any]],
    *,
    lane_id: str,
    head_sha: str,
    tree_sha256: str,
    policy_version: str,
    rereview_units: tuple[str, ...],
    ledger_error: str | None = None,
) -> tuple[bool, tuple[str, ...]]:
    """Decide whether the ledger proves this exact narrow re-review passed.

    Only the last row matching the full identity counts (append-only
    last-write-wins); a corrupted ledger never proves acceptability. A
    non-None ``ledger_error`` (from ``load_narrow_rereview_rows``) is a
    poisoned read: it is returned verbatim as the sole reason and the row
    content is never consulted, so a readable prefix can never prove
    acceptability for a tail the parser could not verify.
    """
    if ledger_error is not None:
        return False, (str(ledger_error),)
    matching = [
        row
        for row in rows
        if str(row.get("lane_id") or "") == str(lane_id or "")
        and str(row.get("head") or "") == str(head_sha or "")
        and str(row.get("narrow_tree_sha256") or "") == str(tree_sha256 or "")
        and str(row.get("narrow_policy_version") or "") == str(policy_version or "")
    ]
    if not matching:
        return False, ("narrow_rereview_not_recorded",)
    last = matching[-1]
    recorded = {str(u) for u in (last.get("narrow_rereview_units") or [])}
    if recorded != {str(u) for u in rereview_units}:
        return False, ("narrow_rereview_scope_mismatch",)
    state = str(last.get("state") or "")
    if state != "pass":
        return False, (f"narrow_rereview_state_{state or 'unknown'}",)
    return True, ()


def build_narrow_verify_ref(
    path: str | Path,
    row: dict[str, Any],
    *,
    seq: int,
) -> str:
    """Build the ``lane_update(verify_ref=...)`` reference for one row.

    ``seq`` is the 1-based position of ``row`` in ``load_narrow_rereview_rows``
    output (the append-only ledger sequence), so the reference pins both the
    file and the exact row.

    Honesty boundary: the returned string is a *draft reconciliation
    pointer* for humans to audit what this local candidate ledger claims.
    It is NOT an authoritative ``verify_ref`` credential: the only
    authoritative verify_ref accepted by the merge gate is issued by the
    human ``verify_receipt_request`` flow after an independent reviewer
    verdict. A draft-built string must never be presented, stored or
    replayed as a signed verification credential.
    """
    name = Path(path).name
    return (
        f"narrow-rereview:{row.get('lane_id', '')}:{str(row.get('head', ''))[:8]}"
        f":tree{str(row.get('narrow_tree_sha256', ''))[:8]}@{name}#seq{int(seq)}"
    )


__all__ = [
    "NARROW_ROW_STATES",
    "NarrowRereviewLedgerError",
    "build_narrow_rereview_row",
    "append_narrow_rereview_row",
    "load_narrow_rereview_rows",
    "narrow_rereview_acceptable",
    "build_narrow_verify_ref",
]
