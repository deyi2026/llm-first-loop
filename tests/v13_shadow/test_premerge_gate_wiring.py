"""V13 push-preflight opt-in wiring for premerge_gate (candidate, default OFF).

The gate is the real read-only premerge entry; the V13 push preflight facts
file is an *additional* rejection input:

- absent ``--v13-push-preflight-json`` keeps the legacy receipt byte-identical;
- a clean facts file keeps PASS and records the evaluated preflight block;
- any HOLD (secrets scan, first-push history scan, force/delete, non-FF,
  unauthorized target) or malformed input rejects the gate additively;
- a failing legacy ``--need`` set still fails with clean V13 facts: the V13
  input never substitutes for the existing checks.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for entry in (str(REPO_ROOT / "scripts"), str(REPO_ROOT / "src")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from premerge_gate import run_gate  # noqa: E402


def _legacy_args(run_id: int = 424242) -> list[str]:
    args = [
        "--mode", "ci", "--event", "push", "--run-id", str(run_id),
        "--head-sha", "a" * 40,
    ]
    for job in ("security-scan", "test", "linux-installer", "ambient-env-gate"):
        args += ["--need", f"{job}=success@{run_id}"]
    return args


def _clean_facts(**overrides) -> dict:
    facts = {
        "local_head": "a" * 40,
        "remote_head": "b" * 40,
        "ancestry_is_fast_forward": True,
        "commit_ids": ["c1", "c2"],
        "first_push": False,
        "target_identity": "repo-main",
        "authorized_targets": ["repo-main"],
        "history_scan_passed": None,
        "secrets_scan_passed": True,
        "receipts_closed": True,
    }
    facts.update(overrides)
    return facts


def _write(tmp_path: Path, payload) -> str:
    path = tmp_path / "v13-push-preflight.json"
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return str(path)


def test_default_off_keeps_legacy_receipt(tmp_path):
    exit_code, receipt = run_gate(_legacy_args())
    assert exit_code == 0
    assert receipt["verdict"] == "pass"
    assert "v13_push_preflight" not in receipt


def test_clean_preflight_keeps_pass_and_records_block(tmp_path):
    facts_path = _write(tmp_path, _clean_facts())
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 0
    assert receipt["verdict"] == "pass"
    block = receipt["v13_push_preflight"]
    assert block["allowed"] is True
    assert block["reason_code"] is None
    assert block["classification"] == "fast_forward"
    assert block["commit_count"] == 2
    assert block["binding_digest"]


def test_secrets_hold_rejects_gate(tmp_path):
    facts_path = _write(tmp_path, _clean_facts(secrets_scan_passed=False))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert receipt["verdict"] == "fail"
    assert "v13_push_preflight_hold:push_secrets_scan_failed" in receipt["reasons"]


def test_first_push_requires_full_history_scan(tmp_path):
    facts_path = _write(tmp_path, _clean_facts(
        first_push=True, history_scan_passed=None,
    ))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_full_history_scan_required"
        in receipt["reasons"]
    )


def test_force_push_is_rejected_by_contract(tmp_path):
    facts_path = _write(tmp_path, _clean_facts(force=True))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_force_rejected" in receipt["reasons"]
    )


def test_non_fast_forward_is_held(tmp_path):
    facts_path = _write(tmp_path, _clean_facts(ancestry_is_fast_forward=False))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_non_fast_forward" in receipt["reasons"]
    )


def test_unauthorized_target_is_held(tmp_path):
    facts_path = _write(
        tmp_path, _clean_facts(target_identity="repo-other"),
    )
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_target_not_authorized"
        in receipt["reasons"]
    )


def test_malformed_json_fails_closed(tmp_path):
    facts_path = _write(tmp_path, "{not json")
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert receipt["verdict"] == "fail"
    assert any(
        r.startswith("v13_push_preflight_hold:v13_input_malformed:")
        for r in receipt["reasons"]
    )


def test_missing_required_field_fails_closed(tmp_path):
    facts = _clean_facts()
    del facts["target_identity"]
    facts_path = _write(tmp_path, facts)
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert any(
        r.startswith(
            "v13_push_preflight_hold:v13_input_malformed:"
            "push_preflight_schema_invalid:target_identity"
        )
        for r in receipt["reasons"]
    )


def test_v13_input_is_additive_never_substitutive(tmp_path):
    args = [
        "--mode", "ci", "--event", "push", "--run-id", "424242",
        "--head-sha", "a" * 40,
    ]
    for job in ("security-scan", "linux-installer", "ambient-env-gate"):
        args += ["--need", f"{job}=success@424242"]
    facts_path = _write(tmp_path, _clean_facts())
    exit_code, receipt = run_gate(args + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert "missing_need:test" in receipt["reasons"]
    assert receipt["v13_push_preflight"]["allowed"] is True


def test_missing_facts_file_fails_closed(tmp_path):
    missing = str(tmp_path / "does-not-exist.json")
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", missing,
    ])
    assert exit_code == 1
    assert any(
        r.startswith("v13_push_preflight_hold:v13_input_malformed:")
        for r in receipt["reasons"]
    )
