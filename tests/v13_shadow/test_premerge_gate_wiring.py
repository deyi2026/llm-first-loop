"""V13 push-preflight opt-in wiring for premerge_gate (candidate, default OFF).

The gate is the real read-only premerge entry; the V13 push preflight facts
file is an *additional* rejection input:

- absent ``--v13-push-preflight-json`` keeps the legacy receipt byte-identical;
- a clean facts file keeps PASS and records the evaluated preflight block;
- scan verdicts are never trusted as bare booleans: secrets/history scans
  must carry an ``objects_digest`` (secrets: the exact pending-set binding)
  and a ``scanner`` identity; unbound or foreign evidence is a HOLD;
- receipt closure must reference concrete receipts;
- any HOLD (secrets scan, first-push history scan, force/delete, non-FF,
  unauthorized target) or malformed input rejects the gate additively;
- a failing legacy ``--need`` set still fails with clean V13 facts: the V13
  input never substitutes for the existing checks.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for entry in (str(REPO_ROOT / "scripts"), str(REPO_ROOT / "src")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from premerge_gate import run_gate  # noqa: E402

_DEFAULT_COMMITS = ["c1", "c2"]


def _pending_digest(commit_ids) -> str:
    normalized = sorted({str(c).strip() for c in commit_ids})
    return hashlib.sha256("\n".join(normalized).encode()).hexdigest()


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
        "commit_ids": list(_DEFAULT_COMMITS),
        "first_push": False,
        "target_identity": "repo-main",
        "authorized_targets": ["repo-main"],
        "history_scan": None,
        "secrets_scan": {
            "verdict": True,
            "objects_digest": _pending_digest(_DEFAULT_COMMITS),
            "scanner": "trufflehog:v1",
        },
        "receipts": {"closed": True, "receipt_refs": ["receipt-1"]},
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
    facts_path = _write(tmp_path, _clean_facts(secrets_scan={
        "verdict": False,
        "objects_digest": _pending_digest(_DEFAULT_COMMITS),
        "scanner": "trufflehog:v1",
    }))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert receipt["verdict"] == "fail"
    assert "v13_push_preflight_hold:push_secrets_scan_failed" in receipt["reasons"]


def test_first_push_requires_full_history_scan(tmp_path):
    facts_path = _write(tmp_path, _clean_facts(
        first_push=True, history_scan=None,
    ))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_full_history_scan_required"
        in receipt["reasons"]
    )


def test_first_push_with_bound_history_scan_passes(tmp_path):
    # first_push 且全历史扫描证据已绑定（对象集 digest + scanner）→ 放行。
    facts_path = _write(tmp_path, _clean_facts(
        first_push=True,
        history_scan={
            "verdict": True,
            "objects_digest": "full-history-objects-digest",
            "scanner": "gitleaks:v1",
        },
    ))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 0
    assert receipt["verdict"] == "pass"
    assert receipt["v13_push_preflight"]["allowed"] is True


def test_secrets_digest_mismatch_is_hold(tmp_path):
    # 扫描对象集 digest 与本次待推集合不符：证据未绑定，HOLD。
    facts_path = _write(tmp_path, _clean_facts(secrets_scan={
        "verdict": True,
        "objects_digest": "0" * 64,
        "scanner": "trufflehog:v1",
    }))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_scan_evidence_unbound"
        in receipt["reasons"]
    )


def test_bare_boolean_scan_verdicts_are_hold(tmp_path):
    # 旧格式裸布尔：调用方输入不是权威，fail closed。
    facts = _clean_facts()
    del facts["secrets_scan"]
    facts["secrets_scan_passed"] = True
    facts_path = _write(tmp_path, facts)
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_scan_evidence_malformed"
        in receipt["reasons"]
    )


def test_receipts_without_refs_are_hold(tmp_path):
    # closed=true 但没有任何回执引用：未绑定声明，HOLD。
    facts_path = _write(tmp_path, _clean_facts(
        receipts={"closed": True, "receipt_refs": []},
    ))
    exit_code, receipt = run_gate(_legacy_args() + [
        "--v13-push-preflight-json", facts_path,
    ])
    assert exit_code == 1
    assert (
        "v13_push_preflight_hold:push_receipt_evidence_missing"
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
