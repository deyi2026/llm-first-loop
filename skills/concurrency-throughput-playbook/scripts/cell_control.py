#!/usr/bin/env python3
"""Pure in-memory control contracts for W7 concurrency cells.

Design-only helper for the concurrency skill. It deliberately performs no I/O,
no network, no subprocess, no simulation and no model call. Every operation is
deterministic and fails closed with a field name and a machine-readable code.

The module is intentionally small: it is a testable reference for the contracts
in the design document, not a replacement for the project runner or budget
ledger.
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import PurePosixPath
from typing import Any

__all__ = [
    "ControlError",
    "manifest_errors",
    "validate_manifest",
    "validate_manifest_set",
    "check_budget_allocation",
    "BudgetLedger",
    "FencedLease",
    "DispatchReconciler",
    "recover_from_records",
    "RampController",
    "CellScheduler",
    "build_schedule",
    "isolation_errors",
    "scan_for_leaks",
    "summarize_cells",
    "inference_label",
    "environment_decision",
    "build_terminal_receipt",
]

MAX_TEXT = 4096
MAX_ID = 200
MAX_PATH = 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REQUIRED_MANIFEST_KEYS = (
    "cell_id",
    "arm",
    "condition",
    "frozen",
    "budget",
    "isolation",
    "output_root",
    "order_class",
)
ORDER_CLASSES = {"baseline", "paired", "exploratory", "control"}
CELL_STATUSES = {"planned", "running", "completed", "failed", "cancelled", "held"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
BUDGET_KEYS = ("tokens", "orders", "actions", "wall_clock_s")


class ControlError(ValueError):
    """Fail-closed control error with a field, code and optional details."""

    def __init__(
        self,
        field: str,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        fields: list[str] | None = None,
    ):
        super().__init__(message)
        self.field = field
        self.code = code
        self.details = dict(details or {})
        self.fields = list(fields or ([field] if field else []))


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text_error(
    value: Any, field: str, *, max_len: int = MAX_TEXT, allow_empty: bool = False
) -> dict[str, str] | None:
    if not isinstance(value, str):
        return {"field": field, "code": "type", "message": f"{field} must be a string"}
    if not allow_empty and not value.strip():
        return {"field": field, "code": "empty", "message": f"{field} must not be empty"}
    if len(value) > max_len:
        return {
            "field": field,
            "code": "too_long",
            "message": f"{field} exceeds {max_len} characters",
        }
    if any(ord(ch) < 32 for ch in value):
        return {
            "field": field,
            "code": "control_character",
            "message": f"{field} contains control characters",
        }
    return None


def _path_error(value: Any, field: str) -> dict[str, str] | None:
    err = _text_error(value, field, max_len=MAX_PATH)
    if err:
        return err
    assert isinstance(value, str)
    if ".." in PurePosixPath(value).parts:
        return {
            "field": field,
            "code": "path_traversal",
            "message": f"{field} must not contain '..'",
        }
    return None


def _budget_errors(budget: Any) -> list[dict[str, str]]:
    if not isinstance(budget, dict):
        return [
            {
                "field": "budget",
                "code": "type",
                "message": "budget must be an object",
            }
        ]
    errors: list[dict[str, str]] = []
    for key in BUDGET_KEYS:
        if key not in budget:
            errors.append(
                {
                    "field": f"budget.{key}",
                    "code": "missing",
                    "message": f"budget.{key} is missing",
                }
            )
            continue
        value = budget[key]
        if value is None:
            continue
        if not _is_number(value):
            errors.append(
                {
                    "field": f"budget.{key}",
                    "code": "type",
                    "message": f"budget.{key} must be a number or null",
                }
            )
            continue
        if key in ("tokens", "orders", "actions") and not _is_int(value):
            errors.append(
                {
                    "field": f"budget.{key}",
                    "code": "type",
                    "message": f"budget.{key} must be an integer or null",
                }
            )
            continue
        if value <= 0:
            errors.append(
                {
                    "field": f"budget.{key}",
                    "code": "non_positive",
                    "message": f"budget.{key} must be positive",
                }
            )
    return errors


def manifest_errors(manifest: Any) -> list[dict[str, str]]:
    """Return all manifest errors; never writes, executes or schedules."""
    if not isinstance(manifest, dict):
        return [{"field": "$", "code": "type", "message": "manifest must be an object"}]
    missing = [key for key in REQUIRED_MANIFEST_KEYS if key not in manifest]
    if missing:
        return [
            {
                "field": key,
                "code": "missing",
                "message": f"{key} is missing",
            }
            for key in missing
        ]

    errors: list[dict[str, str]] = []
    allowed = set(REQUIRED_MANIFEST_KEYS) | {"seed_block", "concurrency", "status"}
    unexpected = sorted(set(manifest) - allowed)
    if unexpected:
        errors.append(
            {
                "field": "manifest",
                "code": "unexpected_key",
                "message": "unexpected manifest key(s): " + ", ".join(unexpected),
            }
        )
    for field in ("cell_id", "arm"):
        err = _text_error(manifest[field], field, max_len=MAX_ID)
        if err:
            errors.append(err)
    if not isinstance(manifest["condition"], dict):
        errors.append(
            {
                "field": "condition",
                "code": "type",
                "message": "condition must be an object",
            }
        )

    frozen = manifest["frozen"]
    if not isinstance(frozen, dict):
        errors.append(
            {"field": "frozen", "code": "type", "message": "frozen must be an object"}
        )
    else:
        for key in ("code_sha", "prereg_sha", "data_sha"):
            value = frozen.get(key)
            if not isinstance(value, str) or not HEX64.fullmatch(value):
                errors.append(
                    {
                        "field": f"frozen.{key}",
                        "code": "invalid_sha",
                        "message": f"frozen.{key} must be 64 lowercase hex characters",
                    }
                )

    errors.extend(_budget_errors(manifest["budget"]))

    isolation = manifest["isolation"]
    if not isinstance(isolation, dict):
        errors.append(
            {
                "field": "isolation",
                "code": "type",
                "message": "isolation must be an object",
            }
        )
    else:
        for key in ("worktree", "session", "cache", "ledger"):
            if key not in isolation:
                errors.append(
                    {
                        "field": f"isolation.{key}",
                        "code": "missing",
                        "message": f"isolation.{key} is missing",
                    }
                )
                continue
            err = _path_error(isolation[key], f"isolation.{key}")
            if err:
                errors.append(err)

    err = _path_error(manifest["output_root"], "output_root")
    if err:
        errors.append(err)

    order_class = manifest.get("order_class", "paired")
    if order_class not in ORDER_CLASSES:
        errors.append(
            {
                "field": "order_class",
                "code": "invalid",
                "message": f"order_class must be one of {sorted(ORDER_CLASSES)}",
            }
        )

    seed_block = manifest.get("seed_block", [0, 0])
    if seed_block is None:
        pass
    elif not isinstance(seed_block, (list, tuple)) or len(seed_block) != 2:
        errors.append(
            {
                "field": "seed_block",
                "code": "invalid",
                "message": "seed_block must be [low, high] or null",
            }
        )
    else:
        low, high = seed_block
        if not (_is_int(low) and _is_int(high)) or low < 0 or high < low:
            errors.append(
                {
                    "field": "seed_block",
                    "code": "invalid",
                    "message": (
                        "seed_block must be two non-negative integers with low <= high"
                    ),
                }
            )

    concurrency = manifest.get("concurrency")
    if concurrency is not None:
        if not isinstance(concurrency, dict):
            errors.append(
                {
                    "field": "concurrency",
                    "code": "type",
                    "message": "concurrency must be an object",
                }
            )
        else:
            workers = concurrency.get("workers", 1)
            if not _is_int(workers) or workers < 1:
                errors.append(
                    {
                        "field": "concurrency.workers",
                        "code": "invalid",
                        "message": "concurrency.workers must be an integer >= 1",
                    }
                )
            per_worker = concurrency.get("per_worker", 1)
            if not _is_number(per_worker) or per_worker <= 0:
                errors.append(
                    {
                        "field": "concurrency.per_worker",
                        "code": "invalid",
                        "message": "concurrency.per_worker must be > 0",
                    }
                )
            interval = concurrency.get("global_interval_ms")
            if interval is not None and (not _is_number(interval) or interval < 0):
                errors.append(
                    {
                        "field": "concurrency.global_interval_ms",
                        "code": "invalid",
                        "message": "global_interval_ms must be a non-negative number or null",
                    }
                )

    status = manifest.get("status", "planned")
    if status not in CELL_STATUSES:
        errors.append(
            {
                "field": "status",
                "code": "invalid",
                "message": f"status must be one of {sorted(CELL_STATUSES)}",
            }
        )
    return errors


def validate_manifest(manifest: Any) -> dict[str, Any]:
    errors = manifest_errors(manifest)
    if errors:
        raise ControlError(
            errors[0]["field"],
            errors[0]["code"],
            "; ".join(item["message"] for item in errors),
            fields=[item["field"] for item in errors],
            details={"errors": errors},
        )
    assert isinstance(manifest, dict)
    return manifest


def _cell_cap(manifest: dict[str, Any]) -> int:
    tokens = manifest.get("budget", {}).get("tokens")
    if not _is_int(tokens) or tokens <= 0:
        raise ControlError(
            "budget.tokens", "invalid_cap", "cell cap must be a positive integer"
        )
    return int(tokens)


def check_budget_allocation(cell_caps: list[int], total_budget: int) -> dict[str, Any]:
    if not isinstance(cell_caps, list) or not cell_caps:
        raise ControlError(
            "cell_caps", "invalid", "cell_caps must be a non-empty list"
        )
    if not _is_int(total_budget) or total_budget <= 0:
        raise ControlError(
            "total_budget", "invalid", "total_budget must be a positive integer"
        )
    caps: list[int] = []
    for index, cap in enumerate(cell_caps):
        if not _is_int(cap) or cap <= 0:
            raise ControlError(
                f"cell_caps[{index}]",
                "invalid",
                "each cell cap must be a positive integer",
            )
        caps.append(int(cap))
    used = sum(caps)
    result = {
        "ok": used <= int(total_budget),
        "sum_caps": used,
        "total_budget": int(total_budget),
        "delta": int(total_budget) - used,
    }
    if not result["ok"]:
        raise ControlError(
            "cell_caps",
            "budget_overcommit",
            f"sum(cell caps)={used} exceeds total budget={total_budget} by {-result['delta']}",
            details=result,
        )
    return result


def validate_manifest_set(
    manifests: list[dict[str, Any]], total_budget: int | None = None
) -> list[dict[str, Any]]:
    if not isinstance(manifests, list) or not manifests:
        raise ControlError(
            "manifests", "invalid", "manifests must be a non-empty list"
        )
    checked: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, manifest in enumerate(manifests):
        item = validate_manifest(manifest)
        cell_id = item["cell_id"]
        if cell_id in seen_ids:
            raise ControlError(
                "cell_id",
                "duplicate",
                f"duplicate cell_id: {cell_id}",
                details={"index": index},
            )
        seen_ids.add(cell_id)
        checked.append(item)
    isolation = isolation_errors(checked)
    if isolation:
        raise ControlError(
            isolation[0]["field"],
            isolation[0]["code"],
            "; ".join(item["message"] for item in isolation),
            fields=[item["field"] for item in isolation],
            details={"errors": isolation},
        )
    if total_budget is not None:
        check_budget_allocation([_cell_cap(item) for item in checked], total_budget)
    return checked


class BudgetLedger:
    """Atomic in-memory ledger; duplicate idempotency keys never double-charge."""

    def __init__(self, total_tokens: int):
        if not _is_int(total_tokens) or total_tokens <= 0:
            raise ControlError(
                "total_tokens", "invalid", "total_tokens must be a positive integer"
            )
        self.total_tokens = int(total_tokens)
        self.available = int(total_tokens)
        self._reservations: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._closed = False

    def reserve(
        self, cell_id: str, tokens: int, idempotency_key: str, attempt: int = 0
    ) -> dict[str, Any]:
        if not isinstance(cell_id, str) or not cell_id:
            raise ControlError(
                "cell_id", "invalid", "cell_id must be a non-empty string"
            )
        if not _is_int(tokens) or tokens <= 0:
            raise ControlError(
                "tokens", "invalid", "tokens must be a positive integer"
            )
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise ControlError(
                "idempotency_key",
                "invalid",
                "idempotency_key must be a non-empty string",
            )
        if not _is_int(attempt) or attempt < 0:
            raise ControlError(
                "attempt", "invalid", "attempt must be a non-negative integer"
            )
        key = (cell_id, idempotency_key)
        with self._lock:
            if self._closed:
                raise ControlError(
                    "ledger", "closed", "ledger is closed; no new reservation"
                )
            existing = self._reservations.get(key)
            if existing is not None:
                if existing["attempt"] != attempt or existing["tokens"] != int(tokens):
                    raise ControlError(
                        "idempotency_key",
                        "conflict",
                        "same idempotency key was reused with different attempt or tokens",
                        details={"existing": dict(existing)},
                    )
                return {**existing, "duplicate": True}
            if int(tokens) > self.available:
                raise ControlError(
                    "budget",
                    "insufficient_budget",
                    f"requested {tokens}, available {self.available}",
                    details={"requested": int(tokens), "available": self.available},
                )
            self.available -= int(tokens)
            record = {
                "cell_id": cell_id,
                "idempotency_key": idempotency_key,
                "attempt": int(attempt),
                "tokens": int(tokens),
                "settled": False,
            }
            self._reservations[key] = record
            return {**record, "duplicate": False}

    def settle(
        self, cell_id: str, idempotency_key: str, used_tokens: int, outcome: str
    ) -> dict[str, Any]:
        if outcome not in TERMINAL_STATUSES:
            raise ControlError(
                "outcome",
                "invalid",
                f"outcome must be one of {sorted(TERMINAL_STATUSES)}",
            )
        if not _is_int(used_tokens) or used_tokens < 0:
            raise ControlError(
                "used_tokens",
                "invalid",
                "used_tokens must be a non-negative integer",
            )
        key = (cell_id, idempotency_key)
        with self._lock:
            record = self._reservations.get(key)
            if record is None:
                raise ControlError(
                    "idempotency_key",
                    "unknown",
                    "cannot settle an unknown reservation",
                )
            if record["settled"]:
                if record["used_tokens"] != used_tokens or record["outcome"] != outcome:
                    raise ControlError(
                        "idempotency_key",
                        "conflict",
                        "settlement differs from existing terminal state",
                    )
                return {**record, "duplicate": True}
            if used_tokens > record["tokens"]:
                raise ControlError(
                    "used_tokens",
                    "over_reservation",
                    "used tokens exceed reserved tokens",
                )
            refund = record["tokens"] - used_tokens
            self.available += refund
            record.update(
                {
                    "settled": True,
                    "used_tokens": used_tokens,
                    "outcome": outcome,
                    "refund": refund,
                }
            )
            return {**record, "duplicate": False}

    def release(self, cell_id: str, idempotency_key: str) -> dict[str, Any]:
        key = (cell_id, idempotency_key)
        with self._lock:
            record = self._reservations.get(key)
            if record is None:
                raise ControlError(
                    "idempotency_key",
                    "unknown",
                    "cannot release an unknown reservation",
                )
            if record["settled"]:
                raise ControlError(
                    "idempotency_key",
                    "already_settled",
                    "cannot release a settled reservation",
                )
            self.available += record["tokens"]
            record.update(
                {
                    "settled": True,
                    "outcome": "cancelled",
                    "used_tokens": 0,
                    "refund": record["tokens"],
                }
            )
            return {**record, "duplicate": False}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_tokens": self.total_tokens,
                "available": self.available,
                "reservations": [dict(item) for item in self._reservations.values()],
                "closed": self._closed,
            }


class FencedLease:
    """Single-writer lease with generation fencing."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.generation = 0
        self.owner: str | None = None

    def claim(self, owner: str) -> dict[str, Any]:
        if not isinstance(owner, str) or not owner:
            raise ControlError(
                "owner", "invalid", "owner must be a non-empty string"
            )
        with self._lock:
            self.generation += 1
            self.owner = owner
            return {"owner": owner, "generation": self.generation}

    def revoke(self) -> None:
        with self._lock:
            self.generation += 1
            self.owner = None

    def check(self, token: dict[str, Any]) -> int:
        if not isinstance(token, dict):
            raise ControlError(
                "lease_token", "invalid", "lease token must be an object"
            )
        with self._lock:
            if (
                token.get("owner") != self.owner
                or token.get("generation") != self.generation
            ):
                raise ControlError(
                    "lease_token",
                    "stale_generation",
                    "lease token is stale; stop new actions and re-claim",
                    details={
                        "token": dict(token),
                        "current_generation": self.generation,
                    },
                )
            return self.generation

    def write(self, token: dict[str, Any], value: Any) -> dict[str, Any]:
        generation = self.check(token)
        return {"accepted": True, "generation": generation, "value": value}


class DispatchReconciler:
    """Dispatch/terminal accounting; closure is computed, never asserted."""

    def __init__(self) -> None:
        self._dispatched: dict[tuple[str, int], dict[str, Any]] = {}
        self._terminal: dict[tuple[str, int], str] = {}
        self._lock = threading.Lock()

    def record_dispatch(
        self, cell_id: str, attempt: int, owner: str, generation: int
    ) -> dict[str, Any]:
        if not isinstance(cell_id, str) or not cell_id:
            raise ControlError(
                "cell_id", "invalid", "cell_id must be a non-empty string"
            )
        if not _is_int(attempt) or attempt < 0:
            raise ControlError(
                "attempt", "invalid", "attempt must be a non-negative integer"
            )
        if not isinstance(owner, str) or not owner:
            raise ControlError(
                "owner", "invalid", "owner must be a non-empty string"
            )
        if not _is_int(generation) or generation < 1:
            raise ControlError(
                "generation", "invalid", "generation must be a positive integer"
            )
        key = (cell_id, int(attempt))
        record = {
            "cell_id": cell_id,
            "attempt": int(attempt),
            "owner": owner,
            "generation": int(generation),
        }
        with self._lock:
            existing = self._dispatched.get(key)
            if existing is not None:
                if existing != record:
                    raise ControlError(
                        "dispatch",
                        "conflict",
                        "dispatch record differs for the same cell/attempt",
                        details={"existing": dict(existing)},
                    )
                return {**record, "duplicate": True}
            self._dispatched[key] = record
            return {**record, "duplicate": False}

    def record_terminal(self, cell_id: str, attempt: int, status: str) -> dict[str, Any]:
        if status not in TERMINAL_STATUSES:
            raise ControlError(
                "status",
                "invalid",
                f"status must be one of {sorted(TERMINAL_STATUSES)}",
            )
        if not _is_int(attempt) or attempt < 0:
            raise ControlError(
                "attempt", "invalid", "attempt must be a non-negative integer"
            )
        key = (cell_id, int(attempt))
        with self._lock:
            if key not in self._dispatched:
                raise ControlError(
                    "terminal",
                    "orphan_terminal",
                    "terminal record has no matching dispatch",
                )
            existing = self._terminal.get(key)
            if existing is not None:
                if existing != status:
                    raise ControlError(
                        "terminal",
                        "conflict",
                        "terminal status differs for the same cell/attempt",
                    )
                return {
                    "cell_id": cell_id,
                    "attempt": attempt,
                    "status": status,
                    "duplicate": True,
                }
            self._terminal[key] = status
            return {
                "cell_id": cell_id,
                "attempt": attempt,
                "status": status,
                "duplicate": False,
            }

    def counts(self) -> dict[str, Any]:
        with self._lock:
            dispatched = len(self._dispatched)
            completed = sum(
                1 for status in self._terminal.values() if status == "completed"
            )
            failed = sum(1 for status in self._terminal.values() if status == "failed")
            cancelled = sum(
                1 for status in self._terminal.values() if status == "cancelled"
            )
            terminal = len(self._terminal)
            in_flight = max(0, dispatched - terminal)
            actual = completed + failed + cancelled + in_flight
            orphan = max(0, terminal - dispatched)
            return {
                "dispatched": dispatched,
                "completed": completed,
                "failed": failed,
                "cancelled": cancelled,
                "in_flight": in_flight,
                "terminal": terminal,
                "orphan_terminals": orphan,
                "closed": orphan == 0 and in_flight == 0 and terminal == dispatched,
                "delta": dispatched - actual,
            }

    def require_closed(self) -> dict[str, Any]:
        counts = self.counts()
        if not counts["closed"]:
            raise ControlError(
                "terminal",
                "not_closed",
                "dispatch/terminal accounting is not closed",
                details=counts,
            )
        return counts


def recover_from_records(
    dispatch_records: list[dict[str, Any]], terminal_records: list[dict[str, Any]]
) -> dict[str, Any]:
    """Read-only recovery: unknown in-flight work is never auto-retried."""
    reconciler = DispatchReconciler()
    for record in dispatch_records:
        reconciler.record_dispatch(**record)
    for record in terminal_records:
        reconciler.record_terminal(**record)
    counts = reconciler.counts()
    return {
        "counts": counts,
        "closed": counts["closed"],
        "action": "close" if counts["closed"] else "read_only_reconcile",
        "retry": False,
        "reason": "dispatch_without_terminal requires idempotency proof before any retry",
    }


class RampController:
    """One-dimension-per-step ramp with HOLD/STOP gates."""

    def __init__(
        self, steps: tuple[int, ...] = (1, 2, 4, 8), error_threshold: float = 0.05
    ):
        if not steps or any(not _is_int(step) or step < 1 for step in steps):
            raise ControlError(
                "steps",
                "invalid",
                "steps must be a non-empty tuple of positive integers",
            )
        if not _is_number(error_threshold) or not 0 <= error_threshold <= 1:
            raise ControlError(
                "error_threshold",
                "invalid",
                "error_threshold must be within [0, 1]",
            )
        self.steps = tuple(int(step) for step in steps)
        self.error_threshold = float(error_threshold)
        self.index = 0
        self.workers = self.steps[0]
        self.state = "BASELINE"
        self.stop_reason: str | None = None
        self.hold_reason: str | None = None

    def observe(
        self,
        *,
        error_rate: float = 0.0,
        duplicate_side_effect: bool = False,
        gate_ok: bool = True,
    ) -> dict[str, Any]:
        if not _is_number(error_rate) or not 0 <= error_rate <= 1:
            raise ControlError(
                "error_rate", "invalid", "error_rate must be within [0, 1]"
            )
        if self.state == "STOP":
            return {
                "state": self.state,
                "workers": self.workers,
                "advanced": False,
                "reason": self.stop_reason,
            }
        if duplicate_side_effect:
            self.state = "STOP"
            self.stop_reason = "duplicate_side_effect"
            return {
                "state": self.state,
                "workers": self.workers,
                "advanced": False,
                "reason": self.stop_reason,
            }
        if error_rate >= self.error_threshold:
            self.state = "STOP"
            self.stop_reason = "error_threshold"
            return {
                "state": self.state,
                "workers": self.workers,
                "advanced": False,
                "reason": self.stop_reason,
            }
        if not gate_ok:
            self.state = "HOLD"
            self.hold_reason = "gate_failed"
            return {
                "state": self.state,
                "workers": self.workers,
                "advanced": False,
                "reason": self.hold_reason,
            }
        if self.index < len(self.steps) - 1:
            self.index += 1
            self.workers = self.steps[self.index]
            self.state = "RAMP"
            return {
                "state": self.state,
                "workers": self.workers,
                "advanced": True,
            }
        self.state = "HOLD"
        self.hold_reason = "max_step"
        return {
            "state": self.state,
            "workers": self.workers,
            "advanced": False,
            "reason": self.hold_reason,
        }


class CellScheduler:
    """Deterministic schedule builder; results are not an input."""

    @staticmethod
    def build_schedule(
        manifests: list[dict[str, Any]],
        total_budget: int | None = None,
        interleave: bool = True,
    ) -> list[str]:
        checked = validate_manifest_set(manifests, total_budget)
        if not interleave:
            return [item["cell_id"] for item in checked]
        groups: dict[str, list[str]] = {}
        for item in checked:
            groups.setdefault(item["arm"], []).append(item["cell_id"])
        schedule: list[str] = []
        while any(groups.values()):
            for arm in sorted(groups):
                if groups[arm]:
                    schedule.append(groups[arm].pop(0))
        return schedule


def build_schedule(
    manifests: list[dict[str, Any]],
    total_budget: int | None = None,
    interleave: bool = True,
) -> list[str]:
    """Module-level convenience wrapper for CellScheduler.build_schedule."""
    return CellScheduler.build_schedule(manifests, total_budget, interleave)


def _under_root(path: str, root: str) -> bool:
    if not isinstance(path, str) or not isinstance(root, str):
        return False
    if ".." in PurePosixPath(path).parts:
        return False
    root_norm = root.rstrip("/") + "/"
    return path.startswith(root_norm) or path == root.rstrip("/")


def _path_parts(path: str) -> tuple[str, ...]:
    return tuple(part for part in PurePosixPath(path).parts if part not in ("", "."))


def _paths_overlap(a: str, b: str) -> bool:
    left, right = _path_parts(a), _path_parts(b)
    if not left or not right:
        return True
    size = min(len(left), len(right))
    return left[:size] == right[:size]


def isolation_errors(
    manifests: list[dict[str, Any]], allowed_root: str | None = None
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    seen: list[tuple[str, str, str]] = []
    for index, manifest in enumerate(manifests):
        if not isinstance(manifest, dict):
            errors.append(
                {
                    "field": f"manifests[{index}]",
                    "code": "type",
                    "message": "manifest must be an object",
                }
            )
            continue
        cell_id = str(manifest.get("cell_id", f"index:{index}"))
        isolation = manifest.get("isolation")
        if not isinstance(isolation, dict):
            errors.append(
                {
                    "field": f"manifests[{index}].isolation",
                    "code": "type",
                    "message": "isolation must be an object",
                }
            )
            continue
        domains: list[tuple[str, str]] = []
        for key in ("worktree", "session", "cache", "ledger"):
            value = isolation.get(key)
            if not isinstance(value, str) or not value:
                errors.append(
                    {
                        "field": f"manifests[{index}].isolation.{key}",
                        "code": "invalid",
                        "message": f"isolation.{key} must be a non-empty string",
                    }
                )
                continue
            if ".." in PurePosixPath(value).parts:
                errors.append(
                    {
                        "field": f"manifests[{index}].isolation.{key}",
                        "code": "invalid_path",
                        "message": f"isolation.{key} must not contain '..'",
                    }
                )
                continue
            if not _path_parts(value):
                errors.append(
                    {
                        "field": f"manifests[{index}].isolation.{key}",
                        "code": "invalid_path",
                        "message": f"isolation.{key} must not be '.' or empty",
                    }
                )
                continue
            if allowed_root is not None and not _under_root(value, allowed_root):
                errors.append(
                    {
                        "field": f"manifests[{index}].isolation.{key}",
                        "code": "outside_allowed_root",
                        "message": f"isolation.{key} is outside allowed root",
                    }
                )
            domains.append((f"isolation.{key}", value))
        output_root = manifest.get("output_root")
        if not isinstance(output_root, str) or not output_root:
            errors.append(
                {
                    "field": f"manifests[{index}].output_root",
                    "code": "invalid",
                    "message": "output_root must be a non-empty string",
                }
            )
        else:
            if ".." in PurePosixPath(output_root).parts:
                errors.append(
                    {
                        "field": f"manifests[{index}].output_root",
                        "code": "invalid_path",
                        "message": "output_root must not contain '..'",
                    }
                )
            elif not _path_parts(output_root):
                errors.append(
                    {
                        "field": f"manifests[{index}].output_root",
                        "code": "invalid_path",
                        "message": "output_root must not be '.' or empty",
                    }
                )
            else:
                if allowed_root is not None and not _under_root(output_root, allowed_root):
                    errors.append(
                        {
                            "field": f"manifests[{index}].output_root",
                            "code": "outside_allowed_root",
                            "message": "output_root is outside allowed root",
                        }
                    )
                domains.append(("output_root", output_root))
        for field_label, value in domains:
            for previous_cell, previous_field, previous_value in seen:
                if _paths_overlap(value, previous_value):
                    code = "duplicate" if value == previous_value else "overlap"
                    errors.append(
                        {
                            "field": f"manifests[{index}].{field_label}",
                            "code": code,
                            "message": (
                                f"{field_label} {code} with "
                                f"{previous_cell}.{previous_field}"
                            ),
                        }
                    )
                    break
        seen.extend((cell_id, field_label, value) for field_label, value in domains)
    return errors

def scan_for_leaks(text: str, forbidden_terms: list[str]) -> list[str]:
    if not isinstance(text, str):
        raise ControlError("text", "invalid", "text must be a string")
    if not isinstance(forbidden_terms, list):
        raise ControlError(
            "forbidden_terms", "invalid", "forbidden_terms must be a list"
        )
    return [
        term
        for term in forbidden_terms
        if isinstance(term, str) and term and term in text
    ]


def summarize_cells(records: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(records, list):
        raise ControlError("records", "invalid", "records must be a list")
    by_status: dict[str, int] = {}
    failed: list[str] = []
    costs: list[int | float] = []
    missing_cost: list[str] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ControlError(
                f"records[{index}]", "invalid", "record must be an object"
            )
        cell_id = str(record.get("cell_id", f"index:{index}"))
        status = str(record.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
        if status in {"failed", "partial", "truncated"}:
            failed.append(cell_id)
        cost = record.get("cost")
        if _is_number(cost):
            costs.append(cost)
        else:
            missing_cost.append(cell_id)
    return {
        "total": len(records),
        "by_status": by_status,
        "failed_or_partial_cells": failed,
        "cost_total": sum(costs) if costs else None,
        "missing_cost_cells": missing_cost,
    }


def _holm_adjust(p_values: list[float]) -> list[float]:
    order = sorted(range(len(p_values)), key=lambda index: p_values[index])
    adjusted = [0.0] * len(p_values)
    running = 0.0
    for rank, index in enumerate(order):
        value = min(1.0, (len(p_values) - rank) * p_values[index])
        running = max(running, value)
        adjusted[index] = running
    return adjusted


def inference_label(
    p_values: list[float],
    alpha: float = 0.05,
    correction: str = "holm",
    best_of_many: bool = False,
) -> dict[str, Any]:
    if best_of_many:
        raise ControlError(
            "analysis",
            "best_of_many_forbidden",
            "best-of-many is not a valid confirmatory analysis",
        )
    if not isinstance(p_values, list) or not p_values:
        raise ControlError(
            "p_values", "invalid", "p_values must be a non-empty list"
        )
    if not _is_number(alpha) or not 0 < alpha < 1:
        raise ControlError("alpha", "invalid", "alpha must be within (0, 1)")
    if any(not _is_number(value) or not 0 <= value <= 1 for value in p_values):
        raise ControlError(
            "p_values", "invalid", "each p-value must be within [0, 1]"
        )
    if correction == "none":
        return {
            "label": "exploratory",
            "significant": False,
            "method": "none",
            "reason": "uncorrected inference cannot be reported as significant",
        }
    if correction != "holm":
        raise ControlError(
            "correction", "invalid", "correction must be 'holm' or 'none'"
        )
    adjusted = _holm_adjust([float(value) for value in p_values])
    significant = [value < alpha for value in adjusted]
    return {
        "label": "confirmatory_holm",
        "significant": any(significant),
        "method": "holm",
        "adjusted_p_values": adjusted,
        "rejected": significant,
    }


def environment_decision(
    *,
    clock_ok: bool = True,
    disk_free_bytes: int = 1,
    min_disk_bytes: int = 1,
    permission_ok: bool = True,
) -> dict[str, Any]:
    reasons: list[str] = []
    if not clock_ok:
        reasons.append("clock")
    if not _is_int(disk_free_bytes) or disk_free_bytes < 0:
        raise ControlError(
            "disk_free_bytes",
            "invalid",
            "disk_free_bytes must be a non-negative integer",
        )
    if not _is_int(min_disk_bytes) or min_disk_bytes < 0:
        raise ControlError(
            "min_disk_bytes",
            "invalid",
            "min_disk_bytes must be a non-negative integer",
        )
    if disk_free_bytes < min_disk_bytes:
        reasons.append("disk")
    if not permission_ok:
        reasons.append("permission")
    return {
        "new_dispatch": not reasons,
        "reasons": reasons,
        "action": "continue" if not reasons else "stop_new_dispatch_read_only_reconcile",
        "preserve_settled_state": True,
    }


def build_terminal_receipt(
    cell_id: str,
    counts: dict[str, int],
    budget_used: int | float | None = None,
    artifact_shas: dict[str, str] | None = None,
    closed: bool | None = None,
) -> dict[str, Any]:
    if not isinstance(cell_id, str) or not cell_id:
        raise ControlError(
            "cell_id", "invalid", "cell_id must be a non-empty string"
        )
    if not isinstance(counts, dict):
        raise ControlError("counts", "invalid", "counts must be an object")
    required = ("dispatched", "completed", "failed", "cancelled", "in_flight")
    if any(key not in counts for key in required):
        raise ControlError("counts", "missing", "counts is missing a required key")
    normalized: dict[str, int] = {}
    for key in required:
        value = counts[key]
        if not _is_int(value) or value < 0:
            raise ControlError(
                f"counts.{key}", "invalid", f"counts.{key} must be a non-negative integer"
            )
        normalized[key] = int(value)
    expected = normalized["dispatched"]
    actual = (
        normalized["completed"]
        + normalized["failed"]
        + normalized["cancelled"]
        + normalized["in_flight"]
    )
    computed_closed = expected == actual and normalized["in_flight"] == 0
    if closed is not None and bool(closed) != computed_closed:
        raise ControlError(
            "terminal.closed",
            "mismatch",
            "terminal.closed must be computed from dispatch/terminal counts",
            details={"computed": computed_closed, "provided": bool(closed)},
        )
    if budget_used is not None and (not _is_number(budget_used) or budget_used < 0):
        raise ControlError(
            "budget.used", "invalid", "budget.used must be a non-negative number or null"
        )
    if not isinstance(artifact_shas, dict) or not artifact_shas:
        raise ControlError(
            "artifacts", "missing", "artifact_shas must be a non-empty object"
        )
    for name, sha in artifact_shas.items():
        if not isinstance(name, str) or not name:
            raise ControlError("artifacts", "invalid", "artifact name must be a string")
        if not isinstance(sha, str) or not HEX64.fullmatch(sha):
            raise ControlError(
                f"artifacts.{name}",
                "invalid_sha",
                "artifact sha must be 64 lowercase hex characters",
            )
    return {
        "schema": "lfl.concurrency.terminal_receipt.v1",
        "cell_id": cell_id,
        "terminal": {
            "counts": normalized,
            "closed": computed_closed,
            "computed": True,
        },
        "budget": {
            "used": budget_used,
            "missing": budget_used is None,
        },
        "artifacts": dict(artifact_shas),
    }
