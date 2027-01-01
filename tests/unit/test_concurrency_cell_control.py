"""W7b pure unit tests for the concurrency cell control contracts.

No network, subprocess, simulation or model calls are used here.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROL_PATH = (
    ROOT / "skills" / "concurrency-throughput-playbook" / "scripts" / "cell_control.py"
)
PLANNER_PATH = (
    ROOT / "skills" / "concurrency-throughput-playbook" / "scripts" / "ramp_planner.py"
)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = _load("cell_control", CONTROL_PATH)


def manifest(cell_id: str = "cell-1", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "cell_id": cell_id,
        "arm": "P1",
        "condition": {"friction": 0.04},
        "frozen": {
            "code_sha": "a" * 64,
            "prereg_sha": "b" * 64,
            "data_sha": "c" * 64,
        },
        "seed_block": [1, 2],
        "budget": {"tokens": 100, "orders": 10, "actions": 100, "wall_clock_s": 60},
        "isolation": {
            "worktree": f".worktrees/{cell_id}",
            "session": f"session-{cell_id}",
            "cache": f"cache-{cell_id}",
            "ledger": f"ledger-{cell_id}",
        },
        "output_root": f"docs/paper/cells/{cell_id}",
        "order_class": "paired",
        "concurrency": {"workers": 1, "per_worker": 1, "global_interval_ms": None},
        "status": "planned",
    }
    item.update(copy.deepcopy(overrides))
    return item


def test_t01_invalid_inputs_fail_closed_without_writing(tmp_path: Path) -> None:
    bad_cases = [
        manifest(cell_id=""),
        manifest(cell_id=None),
        manifest(cell_id="x" * 201),
        manifest(cell_id=123),
        manifest(concurrency={"workers": 0, "per_worker": 1, "global_interval_ms": None}),
        manifest(budget={"tokens": 0, "orders": 10, "actions": 100, "wall_clock_s": 60}),
        manifest(budget={"tokens": -1, "orders": 10, "actions": 100, "wall_clock_s": 60}),
        manifest(frozen={"code_sha": "x" * 63, "prereg_sha": "b" * 64, "data_sha": "c" * 64}),
        manifest(seed_block=[2, 1]),
        manifest(isolation={"worktree": "../escape", "session": "s", "cache": "c", "ledger": "l"}),
        manifest(output_root=""),
    ]
    before = set(tmp_path.iterdir())
    for bad in bad_cases:
        with pytest.raises(cc.ControlError) as excinfo:
            cc.validate_manifest(bad)
        assert excinfo.value.field
        assert excinfo.value.code
        assert str(excinfo.value)
    assert set(tmp_path.iterdir()) == before


def test_t02_missing_manifest_fields_are_listed_and_not_scheduled() -> None:
    errors = cc.manifest_errors({})
    fields = {item["field"] for item in errors}
    assert {"cell_id", "frozen", "budget", "isolation"}.issubset(fields)
    with pytest.raises(cc.ControlError) as excinfo:
        cc.build_schedule([{}])
    assert "cell_id" in excinfo.value.fields


def test_t03_budget_allocation_rejects_overcommit() -> None:
    ok = cc.check_budget_allocation([40, 60], 100)
    assert ok["ok"] is True
    assert ok["delta"] == 0
    with pytest.raises(cc.ControlError) as excinfo:
        cc.check_budget_allocation([60, 50], 100)
    assert excinfo.value.code == "budget_overcommit"
    assert excinfo.value.details["delta"] == -10


def test_t04_ledger_is_atomic_and_never_oversells() -> None:
    ledger = cc.BudgetLedger(100)
    succeeded: list[dict[str, Any]] = []
    failed: list[cc.ControlError] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        try:
            result = ledger.reserve("cell", 10, f"key-{index}")
        except cc.ControlError as exc:
            with lock:
                failed.append(exc)
        else:
            with lock:
                succeeded.append(result)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(succeeded) == 10
    assert len(failed) == 10
    assert ledger.available == 0
    assert ledger.available >= 0


def test_t05_idempotency_key_is_safe_and_attempt_conflicts() -> None:
    ledger = cc.BudgetLedger(100)
    first = ledger.reserve("cell", 10, "same", attempt=0)
    duplicate = ledger.reserve("cell", 10, "same", attempt=0)
    assert first["duplicate"] is False
    assert duplicate["duplicate"] is True
    assert ledger.available == 90
    with pytest.raises(cc.ControlError) as excinfo:
        ledger.reserve("cell", 10, "same", attempt=1)
    assert excinfo.value.code == "conflict"
    other = ledger.reserve("cell", 10, "other", attempt=0)
    assert other["duplicate"] is False
    assert ledger.available == 80
    settled = ledger.settle("cell", "same", 4, "completed")
    assert settled["refund"] == 6
    assert ledger.available == 86


def test_t06_dispatch_terminal_reconciliation_is_closed_only_when_exact() -> None:
    reconciler = cc.DispatchReconciler()
    for attempt in range(10):
        reconciler.record_dispatch("cell", attempt, "owner", 1)
    for attempt in range(6):
        reconciler.record_terminal("cell", attempt, "completed")
    for attempt in range(6, 8):
        reconciler.record_terminal("cell", attempt, "failed")
    reconciler.record_terminal("cell", 8, "cancelled")
    counts = reconciler.counts()
    assert counts["dispatched"] == 10
    assert counts["completed"] == 6
    assert counts["failed"] == 2
    assert counts["cancelled"] == 1
    assert counts["in_flight"] == 1
    assert counts["closed"] is False
    assert counts["delta"] == 0
    reconciler.record_terminal("cell", 9, "cancelled")
    assert reconciler.counts()["closed"] is True
    with pytest.raises(cc.ControlError) as excinfo:
        reconciler.record_terminal("cell", 99, "completed")
    assert excinfo.value.code == "orphan_terminal"


def test_t07_recovery_after_dispatch_is_read_only_and_never_retries() -> None:
    dispatch = [
        {"cell_id": "cell", "attempt": index, "owner": "owner", "generation": 1}
        for index in range(3)
    ]
    terminal = [
        {"cell_id": "cell", "attempt": 0, "status": "completed"},
        {"cell_id": "cell", "attempt": 1, "status": "failed"},
    ]
    result = cc.recover_from_records(dispatch, terminal)
    assert result["closed"] is False
    assert result["retry"] is False
    assert result["action"] == "read_only_reconcile"
    assert result["counts"]["in_flight"] == 1


def test_t08_stale_lease_generation_is_rejected() -> None:
    lease = cc.FencedLease()
    old_token = lease.claim("old-owner")
    lease.revoke()
    new_token = lease.claim("new-owner")
    with pytest.raises(cc.ControlError) as excinfo:
        lease.write(old_token, {"action": "write"})
    assert excinfo.value.code == "stale_generation"
    accepted = lease.write(new_token, {"action": "write"})
    assert accepted["accepted"] is True
    assert accepted["generation"] == new_token["generation"]


def test_t09_ramp_gates_hold_or_stop_and_never_skip_a_step() -> None:
    ramp = cc.RampController(steps=(1, 2, 4, 8))
    assert ramp.workers == 1
    first = ramp.observe(error_rate=0.0, gate_ok=True)
    assert first["workers"] == 2
    assert first["state"] == "RAMP"
    second = ramp.observe(error_rate=0.0, gate_ok=True)
    assert second["workers"] == 4
    stopped = ramp.observe(error_rate=0.0, duplicate_side_effect=True)
    assert stopped["state"] == "STOP"
    assert stopped["workers"] == 4
    stopped_again = ramp.observe(error_rate=0.0, gate_ok=False)
    assert stopped_again["state"] == "STOP"
    assert stopped_again["reason"] == "duplicate_side_effect"

    high_error = cc.RampController(steps=(1, 2, 4))
    assert high_error.observe(error_rate=0.5)["state"] == "STOP"

    held = cc.RampController(steps=(1, 2, 4))
    assert held.observe(error_rate=0.0, gate_ok=False)["state"] == "HOLD"
    assert held.workers == 1


def test_t10_cell_isolation_and_leak_scan_fail_closed() -> None:
    first = manifest("cell-a")
    second = manifest("cell-b")
    assert cc.isolation_errors([first, second]) == []
    second["output_root"] = first["output_root"]
    errors = cc.isolation_errors([first, second])
    assert any(item["code"] == "duplicate" for item in errors)
    with pytest.raises(cc.ControlError):
        cc.validate_manifest_set([first, second])
    assert cc.scan_for_leaks("hidden answer = 42", ["hidden answer"]) == ["hidden answer"]
    bad = manifest("cell-c")
    bad["isolation"]["worktree"] = "../outside"
    with pytest.raises(cc.ControlError) as excinfo:
        cc.validate_manifest(bad)
    assert excinfo.value.code == "path_traversal"


def test_t11_failed_and_partial_cells_stay_in_the_denominator() -> None:
    schedule = cc.build_schedule(
        [manifest("cell-a"), manifest("cell-b"), manifest("cell-c")],
        total_budget=1000,
    )
    assert set(schedule) == {"cell-a", "cell-b", "cell-c"}
    assert len(schedule) == 3
    summary = cc.summarize_cells(
        [
            {"cell_id": "cell-a", "status": "failed", "cost": 10},
            {"cell_id": "cell-b", "status": "partial", "cost": 5},
            {"cell_id": "cell-c", "status": "completed", "cost": 7},
        ]
    )
    assert summary["total"] == 3
    assert summary["by_status"]["failed"] == 1
    assert summary["by_status"]["partial"] == 1
    assert set(summary["failed_or_partial_cells"]) == {"cell-a", "cell-b"}
    assert summary["cost_total"] == 22


def test_t12_uncorrected_inference_is_exploratory_and_best_of_many_is_rejected() -> None:
    exploratory = cc.inference_label([0.01, 0.02], correction="none")
    assert exploratory["label"] == "exploratory"
    assert exploratory["significant"] is False
    corrected = cc.inference_label([0.01, 0.02], correction="holm")
    assert corrected["label"] == "confirmatory_holm"
    assert corrected["significant"] is True
    with pytest.raises(cc.ControlError) as excinfo:
        cc.inference_label([0.01, 0.02], best_of_many=True)
    assert excinfo.value.code == "best_of_many_forbidden"


def test_t13_environment_anomaly_stops_new_dispatch() -> None:
    blocked = cc.environment_decision(
        clock_ok=False, disk_free_bytes=0, min_disk_bytes=1, permission_ok=False
    )
    assert blocked["new_dispatch"] is False
    assert set(blocked["reasons"]) == {"clock", "disk", "permission"}
    assert blocked["action"] == "stop_new_dispatch_read_only_reconcile"
    allowed = cc.environment_decision(
        clock_ok=True, disk_free_bytes=10, min_disk_bytes=1, permission_ok=True
    )
    assert allowed["new_dispatch"] is True


def test_t14_planner_self_test_is_offline_and_plan_only(capsys: pytest.CaptureFixture[str]) -> None:
    planner = _load("ramp_planner", PLANNER_PATH)
    planner._self_test()
    assert "self-test: PASS" in capsys.readouterr().out
    source = PLANNER_PATH.read_text(encoding="utf-8")
    for module in ("socket", "subprocess", "requests", "urllib", "http"):
        assert f"import {module}" not in source
    plan = planner.plan(
        {
            "latency_ms": 30000,
            "workers": 4,
            "global_rpm": 8,
            "budget_tokens": 1000,
            "cell_count": 4,
            "trials_per_cell": 10,
            "serial_tokens": 1000,
            "parallel_tokens": 1000,
        }
    )
    assert plan["status"] == "PLAN_ONLY"
    assert plan["safety"] == {
        "network": False,
        "subprocess": False,
        "simulation": False,
        "model_calls": False,
        "note": plan["safety"]["note"],
    }


def test_t15_terminal_receipt_computes_closed_and_keeps_missing_budget_null() -> None:
    counts = {
        "dispatched": 2,
        "completed": 1,
        "failed": 1,
        "cancelled": 0,
        "in_flight": 0,
    }
    receipt = cc.build_terminal_receipt(
        "cell",
        counts,
        budget_used=None,
        artifact_shas={"result.json": "d" * 64},
    )
    assert receipt["terminal"]["closed"] is True
    assert receipt["terminal"]["computed"] is True
    assert receipt["budget"]["used"] is None
    assert receipt["budget"]["missing"] is True
    with pytest.raises(cc.ControlError) as excinfo:
        cc.build_terminal_receipt(
            "cell", counts, budget_used=None, artifact_shas={"x": "d" * 64}, closed=False
        )
    assert excinfo.value.code == "mismatch"
    with pytest.raises(cc.ControlError) as excinfo:
        cc.build_terminal_receipt("cell", counts, budget_used=None, artifact_shas={})
    assert excinfo.value.code == "missing"


def test_t16_example_manifest_is_synthetic_and_valid() -> None:
    example_path = (
        ROOT
        / "skills"
        / "concurrency-throughput-playbook"
        / "references"
        / "cell_manifest.example.json"
    )
    example = json.loads(example_path.read_text(encoding="utf-8"))
    assert example["cell_id"].endswith("-synthetic")
    assert example["frozen"]["code_sha"] == "0" * 64
    assert cc.validate_manifest(example)["cell_id"] == example["cell_id"]


def test_t17_isolation_rejects_overlapping_paths_and_dotdot() -> None:
    first = manifest(cell_id="cell-1")
    second = manifest(cell_id="cell-2")
    second["isolation"]["session"] = first["isolation"]["session"] + "/child"
    errors = cc.isolation_errors([first, second])
    assert any(item["code"] == "overlap" for item in errors)

    third = manifest(cell_id="cell-3")
    third["isolation"]["cache"] = "tmp/../escape"
    errors = cc.isolation_errors([third])
    assert any(item["code"] == "invalid_path" for item in errors)


def test_t18_non_finite_numbers_are_rejected() -> None:
    bad_budget = manifest(cell_id="cell-budget")
    bad_budget["budget"]["wall_clock_s"] = float("nan")
    errors = cc.manifest_errors(bad_budget)
    assert any(item["field"] == "budget.wall_clock_s" for item in errors)

    bad_interval = manifest(cell_id="cell-interval")
    bad_interval["concurrency"] = {
        "workers": 2,
        "per_worker": 1,
        "global_interval_ms": float("inf"),
    }
    errors = cc.manifest_errors(bad_interval)
    assert any(
        item["field"] == "concurrency.global_interval_ms" for item in errors
    )


def test_t19_seed_block_null_allowed_and_order_class_required() -> None:
    with_null = manifest(cell_id="cell-null-seed")
    with_null["seed_block"] = None
    assert cc.manifest_errors(with_null) == []

    missing_order = manifest(cell_id="cell-no-order")
    missing_order.pop("order_class")
    errors = cc.manifest_errors(missing_order)
    assert any(item["field"] == "order_class" and item["code"] == "missing" for item in errors)


def test_t20_lease_check_returns_generation_and_write_uses_it() -> None:
    lease = cc.FencedLease()
    token = lease.claim("cell-owner")
    assert lease.check(token) == token["generation"]
    written = lease.write(token, {"ok": True})
    assert written["generation"] == token["generation"]
    lease.revoke()
    with pytest.raises(cc.ControlError) as excinfo:
        lease.write(token, {"ok": False})
    assert excinfo.value.code == "stale_generation"


def test_t21_dot_paths_are_rejected() -> None:
    first = manifest(cell_id="cell-dot-1")
    second = manifest(cell_id="cell-dot-2")
    first["isolation"]["worktree"] = "."
    second["isolation"]["worktree"] = "./"
    errors = cc.isolation_errors([first, second])
    assert any(item["code"] == "invalid_path" for item in errors)

    root = manifest(cell_id="cell-dot-output")
    root["output_root"] = "."
    errors = cc.isolation_errors([root])
    assert any(item["code"] == "invalid_path" for item in errors)


def test_t22_budget_tokens_must_be_positive_integer() -> None:
    fractional = manifest(cell_id="cell-fractional")
    fractional["budget"]["tokens"] = 100.5
    errors = cc.manifest_errors(fractional)
    assert any(item["field"] == "budget.tokens" and item["code"] == "type" for item in errors)

    zero = manifest(cell_id="cell-zero")
    zero["budget"]["tokens"] = 0
    errors = cc.manifest_errors(zero)
    assert any(item["field"] == "budget.tokens" and item["code"] == "non_positive" for item in errors)

    extra = manifest(cell_id="cell-extra")
    extra["unexpected"] = True
    errors = cc.manifest_errors(extra)
    assert any(item["code"] == "unexpected_key" for item in errors)


def test_t23_cross_field_write_domain_overlap_is_rejected() -> None:
    first = manifest(cell_id="cell-cross-1")
    second = manifest(cell_id="cell-cross-2")
    first["isolation"]["worktree"] = "tmp/cell-a"
    second["isolation"]["session"] = "tmp/cell-a/child"
    errors = cc.isolation_errors([first, second])
    assert any(item["code"] == "overlap" and "isolation.worktree" in item["message"] for item in errors)


def test_t24_in_flight_blocks_terminal_closure() -> None:
    counts = {
        "dispatched": 2,
        "completed": 1,
        "failed": 0,
        "cancelled": 0,
        "in_flight": 1,
    }
    with pytest.raises(cc.ControlError) as excinfo:
        cc.build_terminal_receipt(
            "cell", counts, budget_used=None,
            artifact_shas={"result.json": "d" * 64}, closed=True,
        )
    assert excinfo.value.code == "mismatch"


def test_t25_explicit_null_ramp_is_rejected() -> None:
    planner = _load("ramp_planner", PLANNER_PATH)
    with pytest.raises(ValueError, match="ramp must be a non-empty list"):
        planner.plan({"latency_ms": 1000, "workers": 1, "ramp": None})


def test_t26_planner_reconciliation_requires_zero_in_flight() -> None:
    planner = _load("ramp_planner", PLANNER_PATH)
    plan = planner.plan(
        {
            "latency_ms": 1000,
            "workers": 1,
            "counts": {
                "dispatched": 2,
                "completed": 1,
                "failed": 0,
                "cancelled": 0,
                "in_flight": 1,
            },
        }
    )
    assert plan["terminal_reconciliation"]["closed"] is False
