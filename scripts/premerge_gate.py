#!/usr/bin/env python3
"""premerge_gate.py --mode ci (B1-1, DESIGN-20261116 v1.9).

Read-only premerge CI gate over a frozen/trusted GitHub run event identity
and the results of the four sibling jobs of .github/workflows/ci.yml
(security-scan / test / linux-installer / ambient-env-gate).

Contract:
- Inputs come ONLY from CLI args (frozen/trusted run event data); no network,
  no repository mutations, no side effects.
- PASS iff all four required sibling needs are present, each with
  result == "success" and (when run_id present) the same run_id as the event,
  and the event identity is complete and non-conflicting. Fail-closed on
  anything else.
- Output: machine-consumable JSON receipt on stdout; exit 0 only on PASS.
  branch_protection.host_verified is always False here (the Host-side
  verification of branch protection is NOT claimed by this script).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REQUIRED_JOBS = (
    "security-scan",
    "test",
    "linux-installer",
    "ambient-env-gate",
)

KNOWN_EVENTS = ("push", "pull_request")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only premerge CI gate (B1-1)")
    p.add_argument("--mode", required=True, choices=("ci",))
    p.add_argument("--event", required=True, help="GitHub event name (push|pull_request)")
    p.add_argument("--run-id", type=int, required=True, help="GitHub Actions run id")
    p.add_argument("--head-sha", default=None, help="push event head SHA")
    p.add_argument("--pr-head-sha", default=None)
    p.add_argument("--pr-base-sha", default=None)
    p.add_argument("--pr-merge-sha", default=None)
    p.add_argument("--needs-json", default=None,
                   help="JSON object {job: {result, run_id?}} for the four siblings")
    p.add_argument("--bind-repo-blobs", action="store_true",
                   help="read-only SHA1 Git blob binding of trusted gate paths")
    p.add_argument("--need", action="append", default=[],
                   help="repeatable: job=result[@run_id], e.g. test=success@424242")
    p.add_argument("--v13-push-preflight-json", default=None,
                   help="V13 opt-in: JSON file of real push preflight facts; "
                        "any HOLD or malformed input rejects the gate "
                        "(absent: byte-identical legacy behavior)")
    return p


def _parse_needs(args: argparse.Namespace,
                 reasons: list[str]) -> dict[str, dict[str, Any]] | None:
    if args.needs_json is not None and args.need:
        reasons.append("input_conflict:needs-json-and-need")
        return None
    if args.needs_json is not None:
        try:
            raw = json.loads(args.needs_json)
        except json.JSONDecodeError as exc:
            reasons.append(f"malformed_needs_json:{exc.msg}")
            return None
        if not isinstance(raw, dict):
            reasons.append("malformed_needs_json:not-an-object")
            return None
        return raw
    if args.need:
        needs: dict[str, dict[str, Any]] = {}
        for item in args.need:
            if "@" in item:
                spec, _, run_raw = item.rpartition("@")
                try:
                    run_id = int(run_raw)
                except ValueError:
                    reasons.append(f"malformed_need:{item}")
                    return None
            else:
                spec, run_id = item, None
            job, sep, result = spec.partition("=")
            if not sep or not job or not result:
                reasons.append(f"malformed_need:{item}")
                return None
            if job in needs:
                reasons.append(f"duplicate_need:{job}")
                return None
            needs[job] = {"result": result}
            if run_id is not None:
                needs[job]["run_id"] = run_id
        return needs
    reasons.append("missing_needs_input")
    return None


def _load_v13_push_preflight_module():
    """Import the candidate V13 push-preflight contract from repo src/.

    scripts/ runs outside the package tree; inject the repo ``src/`` once.
    Import failure is surfaced as OSError to the caller, which fails closed.
    """
    import os as _os
    import sys as _sys

    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    src = _os.path.join(root, "src")
    if src not in _sys.path:
        _sys.path.insert(0, src)
    try:
        from llm_loop.tools.v13_push_preflight import (  # noqa: E501 candidate module
            bind_pending_set,
            classify_update,
            push_preflight_checklist,
        )
    except ImportError as exc:
        # Docstring contract: import defects surface as OSError so run_gate's
        # except (OSError, ValueError) yields a structured HOLD receipt
        # instead of an uncaught traceback.
        raise OSError(f"v13_push_preflight_module_unavailable:{exc}") from exc

    return classify_update, bind_pending_set, push_preflight_checklist


def _evaluate_v13_push_preflight(path: str) -> dict[str, Any]:
    """Evaluate the opt-in V13 push preflight contract on real facts.

    The file must carry the actual Git/push facts (targets, commit ids,
    ancestry, scan verdicts). Shape defects, scan HOLDs and forbidden update
    kinds all come back as ``allowed=false`` with a stable reason code; only
    a fully clean checklist is allowed. This function never signs, never
    pushes and never mutates state: it is an additional rejection input for
    the existing gate, not a bypass.
    """
    import json as _json

    try:
        facts = _json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, _json.JSONDecodeError) as exc:
        raise ValueError(f"push_preflight_file_unreadable:{exc}") from exc
    if not isinstance(facts, dict):
        raise ValueError("push_preflight_schema_invalid")

    def _fact(key, kind):
        value = facts.get(key)
        if kind is bool and isinstance(value, bool):
            return value
        if kind is str and isinstance(value, str):
            return value
        if kind is list and isinstance(value, list):
            return value
        raise ValueError(f"push_preflight_schema_invalid:{key}")

    classify_update, bind_pending_set, push_preflight_checklist = (
        _load_v13_push_preflight_module()
    )
    from llm_loop.tools.v13_push_preflight import (  # noqa: E501 candidate module
        bind_receipt_evidence,
        bind_scan_evidence,
    )

    classification = classify_update(
        local_head=_fact("local_head", str),
        remote_head=_fact("remote_head", str),
        ancestry_is_fast_forward=_fact("ancestry_is_fast_forward", bool),
        force=_fact("force", bool) if "force" in facts else False,
        delete_ref=_fact("delete_ref", bool) if "delete_ref" in facts else False,
    )
    if not classification.allowed:
        return {
            "allowed": False,
            "reason_code": classification.reason_code,
            "required_actions": [],
            "classification": classification.kind,
            "binding_digest": None,
            "commit_count": 0,
        }
    pending = bind_pending_set(
        _fact("commit_ids", list), first_push=_fact("first_push", bool),
    )

    def _hold(reason_code: str) -> dict[str, Any]:
        # Scan/receipt evidence that cannot be bound to this exact pending
        # set is a HOLD, never a pass: a bare boolean or a foreign digest is
        # caller input, not authority (design §7.2).
        return {
            "allowed": False,
            "reason_code": reason_code,
            "required_actions": [],
            "classification": classification.kind,
            "binding_digest": pending.binding_digest,
            "commit_count": pending.commit_count,
        }

    secrets = bind_scan_evidence(
        facts.get("secrets_scan"),
        expected_objects_digest=pending.binding_digest,
    )
    if not secrets.ok:
        return _hold(secrets.reason_code or "push_scan_evidence_unbound")
    history_verdict = None
    if _fact("first_push", bool):
        declared = facts.get("history_scan")
        if declared is None:
            # Undeclared history evidence stays the checklist's own HOLD
            # (push_full_history_scan_required); only a declared-but-unbound
            # evidence object is an evidence defect.
            history_verdict = None
        else:
            history = bind_scan_evidence(declared)
            if not history.ok:
                return _hold(history.reason_code or "push_scan_evidence_unbound")
            history_verdict = history.verdict
    receipts_closed, receipts_error = bind_receipt_evidence(
        facts.get("receipts")
    )
    if receipts_error is not None:
        return _hold(receipts_error)
    verdict = push_preflight_checklist(
        target_identity=_fact("target_identity", str),
        authorized_targets=_fact("authorized_targets", list),
        pending_set=pending,
        ancestry_is_fast_forward=_fact("ancestry_is_fast_forward", bool),
        history_scan_passed=history_verdict,
        secrets_scan_passed=bool(secrets.verdict),
        receipts_closed=bool(receipts_closed),
    )
    return {
        "allowed": bool(verdict.allowed),
        "reason_code": verdict.reason_code,
        "required_actions": list(verdict.required_actions),
        "classification": classification.kind,
        "binding_digest": pending.binding_digest,
        "commit_count": pending.commit_count,
    }


def run_gate(argv: list[str] | None = None) -> tuple[int, dict[str, Any]]:
    args = _build_parser().parse_args(argv)
    reasons: list[str] = []
    identity: dict[str, Any] = {}
    event = args.event
    if args.run_id <= 0:
        reasons.append("invalid_run_id")
    if event not in KNOWN_EVENTS:
        reasons.append(f"unknown_event:{event}")
        receipt = {
            "mode": "ci", "verdict": "error", "event": event,
            "run_id": args.run_id, "required_jobs": list(REQUIRED_JOBS),
            "identity": identity, "same_run": False, "all_success": False,
            "read_only": True, "branch_protection": {"host_verified": False},
            "reasons": reasons, "exit_code": 2,
        }
        return 2, receipt

    pr_flags_used = any(
        v is not None
        for v in (args.pr_head_sha, args.pr_base_sha, args.pr_merge_sha)
    )
    if event == "push":
        if not args.head_sha or not _SHA.fullmatch(args.head_sha):
            reasons.append("identity_incomplete:push-head-sha-invalid")
        else:
            identity["push_head_sha"] = args.head_sha
        if pr_flags_used:
            reasons.append("identity_conflict:pr-flags-with-push-event")
    else:  # pull_request
        if args.head_sha:
            reasons.append("identity_conflict:head-sha-with-pr-event")
        if args.pr_head_sha:
            identity["pr_head_sha"] = args.pr_head_sha
        if args.pr_base_sha:
            identity["pr_base_sha"] = args.pr_base_sha
        if args.pr_merge_sha:
            identity["pr_merge_sha"] = args.pr_merge_sha
        if not all(
            isinstance(sha, str) and _SHA.fullmatch(sha)
            for sha in (args.pr_head_sha, args.pr_base_sha, args.pr_merge_sha)
        ):
            reasons.append("identity_incomplete:pr-sha-missing-or-invalid")

    if any(r.startswith("identity_conflict") for r in reasons):
        receipt = {
            "mode": "ci", "verdict": "error", "event": event,
            "run_id": args.run_id, "required_jobs": list(REQUIRED_JOBS),
            "identity": identity, "same_run": False, "all_success": False,
            "read_only": True, "branch_protection": {"host_verified": False},
            "reasons": reasons, "exit_code": 2,
        }
        return 2, receipt

    needs = _parse_needs(args, reasons)
    if needs is None:
        verdict = "error"
        exit_code = 2
        same_run = all_success = False
    else:
        for job in sorted(set(needs) - set(REQUIRED_JOBS)):
            reasons.append(f"unexpected_need:{job}")
        same_run = True
        all_success = True
        for job in REQUIRED_JOBS:
            entry = needs.get(job)
            if not isinstance(entry, dict) or not entry:
                reasons.append(f"missing_need:{job}")
                all_success = False
                continue
            result = entry.get("result")
            entry_run = entry.get("run_id", args.run_id)
            if entry_run != args.run_id:
                reasons.append(
                    f"identity_mismatch:{job}:run_id={entry_run}!={args.run_id}"
                )
                same_run = False
            if result != "success":
                reasons.append(f"need_not_success:{job}:{result}")
                all_success = False
        if sum(1 for r in reasons if r.startswith("unexpected_need:")) > 0:
            all_success = False
        verdict = "pass" if (all_success and same_run and not reasons) else "fail"
        exit_code = 0 if verdict == "pass" else 1

    v13_preflight: dict[str, Any] | None = None
    if args.v13_push_preflight_json:
        try:
            v13_preflight = _evaluate_v13_push_preflight(
                args.v13_push_preflight_json
            )
        except (OSError, ValueError) as exc:
            v13_preflight = {
                "allowed": False,
                "reason_code": f"v13_input_malformed:{exc}",
                "required_actions": [], "classification": "unknown",
                "binding_digest": None, "commit_count": 0,
            }
        receipt_reason = v13_preflight.get("reason_code")
        if not v13_preflight.get("allowed"):
            reasons.append(f"v13_push_preflight_hold:{receipt_reason}")
            if verdict == "pass":
                verdict = "fail"
                exit_code = 1

    receipt = {
        "mode": "ci", "verdict": verdict, "event": event,
        "run_id": args.run_id, "required_jobs": list(REQUIRED_JOBS),
        "identity": identity, "same_run": same_run, "all_success": all_success,
        "read_only": True, "branch_protection": {"host_verified": False},
        "reasons": reasons, "exit_code": exit_code,
    }
    if v13_preflight is not None:
        receipt["v13_push_preflight"] = v13_preflight
    if args.bind_repo_blobs:
        try:
            from pathlib import Path

            from premerge_host import _GATE_PATHS, _blob_sha

            blobs = {}
            for name in _GATE_PATHS:
                path = Path(name)
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                    raise OSError("gate_path_unavailable")
                blobs[name] = _blob_sha(path.read_bytes())
            receipt["gate_blobs"] = blobs
        except (OSError, ValueError):
            receipt["reasons"].append("gate_blob_binding_unavailable")
            receipt["verdict"] = "error"
            receipt["exit_code"] = 2
            exit_code = 2
    return exit_code, receipt


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--mode=host" in args or (
        "--mode" in args and args.index("--mode") + 1 < len(args)
        and args[args.index("--mode") + 1] == "host"
    ):
        from premerge_host import main as host_main

        return host_main(args)
    exit_code, receipt = run_gate(args)
    json.dump(receipt, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
