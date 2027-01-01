#!/usr/bin/env python3
"""Offline concurrency ramp planner (stdlib only; no network, no subprocess).

Computes Little's-Law style throughput ceilings, a gated ramp plan, budget
allocation checks, and dispatch/terminal reconciliation. It never starts a
worker, calls a provider, or reads anything outside the supplied JSON/args.

Usage:
  python3 ramp_planner.py --self-test
  python3 ramp_planner.py --config plan.json
  python3 ramp_planner.py --latency-ms 30000 --workers 4 --global-rpm 8 \
      --budget-tokens 1000000 --cell-count 4 --trials-per-cell 10
  python3 ramp_planner.py --config plan.json --json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

FORBIDDEN_IMPORTS = ("socket", "subprocess", "requests", "urllib", "http")


def _num(value, name, minimum=None, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    value = float(value)
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"{name} must be finite")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    if not allow_zero and value == 0:
        raise ValueError(f"{name} must be non-zero")
    return value


def _int(value, name, minimum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _validate_counts(counts):
    if not isinstance(counts, dict):
        raise ValueError("counts must be an object")
    keys = ("dispatched", "completed", "failed", "cancelled", "in_flight")
    unknown = sorted(set(counts) - set(keys))
    if unknown:
        raise ValueError(f"counts has unknown keys: {unknown}")
    out = {}
    for key in keys:
        if key not in counts:
            raise ValueError(f"counts missing {key}")
        out[key] = _int(counts[key], f"counts.{key}", minimum=0)
    return out


def _ramp_plan(single_rpm, global_rpm, max_workers, requested):
    explicit = requested is not None
    if not explicit:
        requested = [1, 2, 4, 8]
    if not isinstance(requested, list) or not requested:
        raise ValueError("ramp must be a non-empty list of integers")
    if len(requested) > 64:
        raise ValueError("ramp must contain at most 64 steps")
    steps = []
    for item in requested:
        step = _int(item, "ramp step", minimum=1)
        if step > max_workers:
            if explicit:
                raise ValueError(
                    f"ramp step {step} exceeds max_workers {max_workers}"
                )
            continue
        if step not in steps:
            steps.append(step)
    if 1 not in steps:
        steps.insert(0, 1)
    steps = sorted(set(steps))
    plan = []
    for step in steps:
        expected = single_rpm * step
        if global_rpm is not None:
            expected = min(expected, global_rpm)
        plan.append(
            {
                "workers": step,
                "expected_rpm": round(expected, 6),
                "gate": (
                    "no_new_429_5xx_timeout_duplicate_side_effect "
                    "+ throughput_near_expected + p95_and_queue_ok "
                    "+ terminal_reconciliation_closed"
                ),
            }
        )
    return plan


def plan(config):
    if not isinstance(config, dict):
        raise ValueError("config must be a JSON object")
    latency_ms = _num(config.get("latency_ms"), "latency_ms", minimum=0.001)
    workers = _int(config.get("workers", 1), "workers", minimum=1)
    per_worker = _num(
        config.get("per_worker_concurrency", 1),
        "per_worker_concurrency",
        minimum=0.001,
    )
    global_rpm = config.get("global_rpm")
    if global_rpm is not None:
        global_rpm = _num(global_rpm, "global_rpm", minimum=0.001)

    single_rpm = 60000.0 / latency_ms * per_worker
    raw_rpm = single_rpm * workers
    theoretical_rpm = min(raw_rpm, global_rpm) if global_rpm is not None else raw_rpm
    little_law_in_flight = theoretical_rpm / 60.0 * (latency_ms / 1000.0)
    speedup = theoretical_rpm / single_rpm if single_rpm else None
    efficiency = speedup / workers if speedup is not None else None

    budget_tokens = config.get("budget_tokens")
    cell_count = config.get("cell_count")
    trials_per_cell = config.get("trials_per_cell")
    cell_caps = config.get("cell_caps")
    budget = {
        "provided": budget_tokens is not None,
        "total_tokens": None,
        "cell_count": None,
        "trials_per_cell": None,
        "per_cell_tokens": None,
        "cell_caps": None,
        "allocation_ok": None,
        "parallel_tokens": None,
        "serial_tokens": None,
        "budget_neutrality": None,
    }
    if budget_tokens is not None:
        budget_tokens = _num(budget_tokens, "budget_tokens", minimum=0.0, allow_zero=True)
        budget["total_tokens"] = budget_tokens
    if cell_count is not None:
        cell_count = _int(cell_count, "cell_count", minimum=1)
        budget["cell_count"] = cell_count
    if trials_per_cell is not None:
        trials_per_cell = _int(trials_per_cell, "trials_per_cell", minimum=0)
        budget["trials_per_cell"] = trials_per_cell
    if cell_caps is not None:
        if not isinstance(cell_caps, list) or not cell_caps:
            raise ValueError("cell_caps must be a non-empty list")
        if cell_count is not None and len(cell_caps) != cell_count:
            raise ValueError("cell_caps length must equal cell_count")
        caps = []
        for index, cap in enumerate(cell_caps):
            caps.append(_num(cap, f"cell_caps[{index}]", minimum=0.0, allow_zero=True))
        budget["cell_caps"] = caps
        if budget_tokens is not None:
            budget["allocation_ok"] = sum(caps) <= budget_tokens + 1e-9
    elif budget_tokens is not None and cell_count is not None:
        per_cell = budget_tokens / cell_count
        budget["per_cell_tokens"] = per_cell
        budget["allocation_ok"] = per_cell * cell_count <= budget_tokens + 1e-9
    serial_tokens = config.get("serial_tokens")
    parallel_tokens = config.get("parallel_tokens")
    if serial_tokens is not None:
        serial_tokens = _num(serial_tokens, "serial_tokens", minimum=0.0, allow_zero=True)
        budget["serial_tokens"] = serial_tokens
    if parallel_tokens is not None:
        parallel_tokens = _num(parallel_tokens, "parallel_tokens", minimum=0.0, allow_zero=True)
        budget["parallel_tokens"] = parallel_tokens
    if serial_tokens is not None and parallel_tokens is not None and serial_tokens > 0:
        budget["budget_neutrality"] = (parallel_tokens - serial_tokens) / serial_tokens

    max_workers = _int(config.get("max_workers", workers), "max_workers", minimum=1)
    if "ramp" in config and config["ramp"] is None:
        raise ValueError("ramp must be a non-empty list of integers")
    ramp = _ramp_plan(single_rpm, global_rpm, max_workers, config.get("ramp"))

    counts = config.get("counts")
    reconciliation = {"provided": False, "closed": None, "expected": None, "actual": None, "delta": None}
    if counts is not None:
        counts = _validate_counts(counts)
        expected = counts["dispatched"]
        actual = counts["completed"] + counts["failed"] + counts["cancelled"] + counts["in_flight"]
        reconciliation = {
            "provided": True,
            "closed": expected == actual and counts["in_flight"] == 0,
            "expected": expected,
            "actual": actual,
            "delta": expected - actual,
        }

    warnings = []
    if global_rpm is not None and raw_rpm > global_rpm:
        warnings.append(
            "global_rpm_is_bottleneck: adding workers will not raise throughput; "
            "change global pacing or reduce per-request latency first"
        )
    if budget["allocation_ok"] is False:
        warnings.append("budget_overcommit: sum(cell caps) exceeds global budget")
    if reconciliation["provided"] and not reconciliation["closed"]:
        warnings.append("terminal_mismatch: dispatched != completed+failed+cancelled+in_flight")
    if budget["budget_neutrality"] is None and budget_tokens is not None:
        warnings.append(
            "budget_neutrality_not_computable: provide serial_tokens and parallel_tokens "
            "from real runs; concurrency must not be assumed budget-neutral"
        )

    return {
        "schema": "lfl.concurrency.ramp_plan.v1",
        "status": "PLAN_ONLY",
        "inputs": {
            "latency_ms": latency_ms,
            "workers": workers,
            "per_worker_concurrency": per_worker,
            "global_rpm": global_rpm,
            "max_workers": max_workers,
        },
        "throughput": {
            "single_worker_rpm": round(single_rpm, 6),
            "raw_rpm": round(raw_rpm, 6),
            "theoretical_rpm": round(theoretical_rpm, 6),
            "little_law_in_flight": round(little_law_in_flight, 6),
            "speedup_vs_one_worker": round(speedup, 6) if speedup is not None else None,
            "parallel_efficiency": round(efficiency, 6) if efficiency is not None else None,
        },
        "budget": budget,
        "ramp_plan": ramp,
        "terminal_reconciliation": reconciliation,
        "warnings": warnings,
        "safety": {
            "network": False,
            "subprocess": False,
            "simulation": False,
            "model_calls": False,
            "note": "planner only; it cannot start, resume, or retry any task",
        },
    }


def _self_test():
    base = {
        "latency_ms": 30000,
        "workers": 4,
        "global_rpm": 8,
        "budget_tokens": 1000,
        "cell_count": 4,
        "trials_per_cell": 10,
        "serial_tokens": 1000,
        "parallel_tokens": 1000,
        "counts": {"dispatched": 10, "completed": 6, "failed": 2, "cancelled": 1, "in_flight": 1},
    }
    result = plan(base)
    assert result["status"] == "PLAN_ONLY"
    assert result["throughput"]["single_worker_rpm"] == 2.0
    assert result["throughput"]["raw_rpm"] == 8.0
    assert result["throughput"]["theoretical_rpm"] == 8.0
    assert result["budget"]["allocation_ok"] is True
    assert result["budget"]["budget_neutrality"] == 0.0
    assert result["terminal_reconciliation"]["closed"] is False
    closed = dict(base)
    closed["counts"] = {
        "dispatched": 10,
        "completed": 7,
        "failed": 2,
        "cancelled": 1,
        "in_flight": 0,
    }
    assert plan(closed)["terminal_reconciliation"]["closed"] is True
    assert result["ramp_plan"][0]["workers"] == 1
    assert result["safety"]["network"] is False

    over = dict(base)
    over["budget_tokens"] = 3
    over["cell_count"] = 4
    over["cell_caps"] = [2, 2, 2, 2]
    over["serial_tokens"] = None
    over["parallel_tokens"] = None
    over["counts"] = None
    result = plan(over)
    assert result["budget"]["allocation_ok"] is False
    assert any("budget_overcommit" in warning for warning in result["warnings"])

    mismatch = dict(base)
    mismatch["counts"] = {"dispatched": 10, "completed": 6, "failed": 2, "cancelled": 1, "in_flight": 0}
    result = plan(mismatch)
    assert result["terminal_reconciliation"]["closed"] is False
    assert any("terminal_mismatch" in warning for warning in result["warnings"])

    for bad in (
        {"latency_ms": 0},
        {"latency_ms": -1},
        {"latency_ms": 1000, "workers": 0},
        {"latency_ms": 1000, "counts": {"dispatched": 1}},
        {"latency_ms": 1000, "ramp": [0]},
        {"latency_ms": 1000, "ramp": []},
        {"latency_ms": 1000, "ramp": "abc"},
        {"latency_ms": 1000, "max_workers": 2, "ramp": [4]},
    ):
        try:
            plan(bad)
        except ValueError:
            pass
        else:  # pragma: no cover - defensive
            raise AssertionError(f"expected ValueError for {bad!r}")

    source = Path(__file__).read_text(encoding="utf-8")
    for module in FORBIDDEN_IMPORTS:
        assert f"import {module}" not in source, f"forbidden import: {module}"
        assert f"from {module} import" not in source, f"forbidden import: {module}"
        assert f'import_module("{module}")' not in source, f"forbidden import: {module}"
        assert f"import_module('{module}')" not in source, f"forbidden import: {module}"
        assert f'__import__("{module}")' not in source, f"forbidden import: {module}"
        assert f"__import__('{module}')" not in source, f"forbidden import: {module}"
    print("self-test: PASS (cases + forbidden-import scan)")


def _load_config(args):
    if args.config:
        raw = Path(args.config).read_text(encoding="utf-8")
        config = json.loads(raw)
        if not isinstance(config, dict):
            raise ValueError("config file must contain a JSON object")
        return config
    config = {}
    if args.latency_ms is not None:
        config["latency_ms"] = args.latency_ms
    if args.workers is not None:
        config["workers"] = args.workers
    if args.per_worker_concurrency is not None:
        config["per_worker_concurrency"] = args.per_worker_concurrency
    if args.global_rpm is not None:
        config["global_rpm"] = args.global_rpm
    if args.budget_tokens is not None:
        config["budget_tokens"] = args.budget_tokens
    if args.cell_count is not None:
        config["cell_count"] = args.cell_count
    if args.trials_per_cell is not None:
        config["trials_per_cell"] = args.trials_per_cell
    if args.serial_tokens is not None:
        config["serial_tokens"] = args.serial_tokens
    if args.parallel_tokens is not None:
        config["parallel_tokens"] = args.parallel_tokens
    if args.max_workers is not None:
        config["max_workers"] = args.max_workers
    if args.counts:
        config["counts"] = json.loads(args.counts)
    if args.ramp:
        config["ramp"] = json.loads(args.ramp)
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline concurrency ramp planner")
    parser.add_argument("--config", help="JSON config path")
    parser.add_argument("--latency-ms", type=float)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--per-worker-concurrency", type=float)
    parser.add_argument("--global-rpm", type=float)
    parser.add_argument("--budget-tokens", type=float)
    parser.add_argument("--cell-count", type=int)
    parser.add_argument("--trials-per-cell", type=int)
    parser.add_argument("--serial-tokens", type=float)
    parser.add_argument("--parallel-tokens", type=float)
    parser.add_argument("--max-workers", type=int)
    parser.add_argument("--counts", help='JSON object, e.g. {"dispatched":10,...}')
    parser.add_argument("--ramp", help='JSON integer list, e.g. [1,2,4,8]')
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        _self_test()
        return 0
    try:
        result = plan(_load_config(args))
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
        return 0
    print(f"status: {result['status']}")
    print(f"single_worker_rpm: {result['throughput']['single_worker_rpm']}")
    print(f"theoretical_rpm: {result['throughput']['theoretical_rpm']}")
    print(f"little_law_in_flight: {result['throughput']['little_law_in_flight']}")
    print(f"parallel_efficiency: {result['throughput']['parallel_efficiency']}")
    print("ramp_plan:")
    for step in result["ramp_plan"]:
        print(f"  workers={step['workers']} expected_rpm={step['expected_rpm']} gate={step['gate']}")
    print("budget:")
    print(json.dumps(result["budget"], ensure_ascii=False, indent=2))
    print("terminal_reconciliation:")
    print(json.dumps(result["terminal_reconciliation"], ensure_ascii=False, indent=2))
    if result["warnings"]:
        print("warnings:")
        for warning in result["warnings"]:
            print(f"  - {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
