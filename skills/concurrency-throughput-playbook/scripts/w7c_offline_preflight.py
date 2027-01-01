#!/usr/bin/env python3
"""W7c offline preflight for the 1->2->4 concurrency pilot.

This script is a plan-only harness. It never starts a simulation, model call,
provider request, subprocess, network request, or file write. It exercises the
W7b contracts on a synthetic three-cell plan and emits a receipt-shaped plan.
It is NOT the W7c real pilot and must never be reported as measured throughput.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from typing import Any, Callable

from cell_control import (
    ControlError,
    build_schedule,
    check_budget_allocation,
    isolation_errors,
    validate_manifest,
    validate_manifest_set,
)

TOTAL_BUDGET = 750_000
CELL_CAP = 250_000
LEVELS = (1, 2, 4)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _manifest(level: int) -> dict[str, Any]:
    cell_id = f"W7C-offline-w{level}"
    return {
        "cell_id": cell_id,
        "arm": "W7C-offline",
        "condition": {"workers": level, "synthetic": True},
        "frozen": {
            "code_sha": _sha("w7c-offline-code-placeholder"),
            "prereg_sha": _sha("w7c-offline-no-prereg"),
            "data_sha": _sha("w7c-offline-synthetic-data"),
        },
        "seed_block": [0, 1],
        "budget": {
            "tokens": CELL_CAP,
            "orders": 24,
            "actions": 240,
            "wall_clock_s": 1800,
        },
        "isolation": {
            "worktree": f".worktrees/{cell_id}",
            "session": cell_id,
            "cache": cell_id,
            "ledger": cell_id,
        },
        "output_root": f"docs/paper/cells/{cell_id}",
        "order_class": "exploratory",
        "concurrency": {
            "workers": level,
            "per_worker": 1,
            "global_interval_ms": None,
        },
        "status": "held",
    }


def build_plan() -> dict[str, Any]:
    manifests = [_manifest(level) for level in LEVELS]
    checked = validate_manifest_set(manifests, TOTAL_BUDGET)
    isolation = isolation_errors(checked)
    if isolation:
        raise ControlError(
            isolation[0]["field"],
            isolation[0]["code"],
            "; ".join(item["message"] for item in isolation),
            fields=[item["field"] for item in isolation],
            details={"errors": isolation},
        )
    schedule = build_schedule(checked, TOTAL_BUDGET, interleave=True)
    receipts = []
    for item in checked:
        counts = {
            "dispatched": 0,
            "completed": 0,
            "failed": 0,
            "cancelled": 0,
            "in_flight": 0,
        }
        closed = (
            counts["dispatched"]
            == counts["completed"]
            + counts["failed"]
            + counts["cancelled"]
            + counts["in_flight"]
        )
        receipt = {
            "schema": "lfl.concurrency.w7c_offline_preflight_receipt.v1",
            "cell_id": item["cell_id"],
            "terminal": {"counts": counts, "closed": closed, "computed": True},
            "budget": {"used": None, "missing": True},
            "artifacts": {},
            "synthetic": True,
            "artifact_note": "plan-only; no file artifact digest",
        }
        if receipt["terminal"]["closed"] is not True:
            raise ControlError(
                "terminal.closed",
                "mismatch",
                "zero-count preflight receipt must be closed",
            )
        if receipt["budget"]["missing"] is not True:
            raise ControlError(
                "budget.used",
                "mismatch",
                "offline preflight has no measured budget",
            )
        receipts.append(receipt)
    return {
        "schema": "lfl.concurrency.w7c_offline_preflight.v1",
        "mode": "OFFLINE_PREFLIGHT_ONLY",
        "real_pilot_started": False,
        "levels": list(LEVELS),
        "total_budget": TOTAL_BUDGET,
        "schedule": schedule,
        "cells": [
            {
                "cell_id": item["cell_id"],
                "workers": item["concurrency"]["workers"],
                "budget": item["budget"],
                "isolation": item["isolation"],
                "output_root": item["output_root"],
                "status": item["status"],
            }
            for item in checked
        ],
        "receipts": receipts,
        "guards": {
            "no_io": True,
            "no_network": True,
            "no_subprocess": True,
            "no_simulation": True,
            "no_model_call": True,
            "no_file_write": True,
        },
        "warnings": [
            "This is a synthetic plan-only preflight; it is not a W7c real pilot.",
            "No throughput, p50/p95, error-rate, or budget-consumption measurement exists.",
        ],
        "unverified": [
            "real preregistration and existing quota not confirmed",
            "real provider rate limits and routing not measured",
            "real cell isolation and terminal receipts not produced",
        ],
    }


def _expect_error(fn: Callable[[], Any], code: str) -> None:
    try:
        fn()
    except ControlError as exc:
        if exc.code != code:
            raise AssertionError(f"expected {code}, got {exc.code}") from exc
        return
    raise AssertionError(f"expected ControlError {code}, nothing raised")


def self_test() -> int:
    plan = build_plan()
    assert plan["real_pilot_started"] is False
    assert plan["levels"] == [1, 2, 4]
    assert plan["schedule"] == [
        "W7C-offline-w1",
        "W7C-offline-w2",
        "W7C-offline-w4",
    ]
    assert len(plan["receipts"]) == 3
    assert all(r["terminal"]["closed"] is True for r in plan["receipts"])
    assert all(r["budget"]["missing"] is True for r in plan["receipts"])

    _expect_error(
        lambda: check_budget_allocation([CELL_CAP] * 3, CELL_CAP * 2),
        "budget_overcommit",
    )
    duplicate = [_manifest(level) for level in LEVELS]
    duplicate[1]["isolation"]["session"] = duplicate[0]["isolation"]["session"]
    _expect_error(lambda: validate_manifest_set(duplicate, TOTAL_BUDGET), "duplicate")
    missing = _manifest(1)
    missing.pop("cell_id")
    _expect_error(lambda: validate_manifest(missing), "missing")
    print(
        "W7C_OFFLINE_PREFLIGHT PASS: plan-only 1->2->4 cells, "
        "zero-count receipts closed, budget missing=null, no I/O or execution"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run fail-closed assertions and print one PASS line",
    )
    parser.add_argument(
        "--plan",
        action="store_true",
        help="print the synthetic offline plan as JSON (no execution)",
    )
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.plan:
        print(json.dumps(build_plan(), ensure_ascii=False, indent=2))
        return 0
    parser.error("choose --self-test or --plan")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
