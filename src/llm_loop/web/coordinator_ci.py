"""Bounded CI terminal continuation, reusing the accepted dispatch and queue.

Only an explicitly authorized coordinator card can request this observation.
The observer is an ordinary Worker Job, never a review or merge credential.
No network I/O or model call occurs in the queue dispatcher.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import time
from pathlib import Path
from typing import Any

from llm_loop.core.run_context import CIObserverRegistration

logger = logging.getLogger(__name__)

_SHA = re.compile(r"[0-9a-f]{40}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def _observer_entry() -> str:
    """Trusted observer entry, pinned to the running service's own tree.

    Derived from the loaded llm_loop package location — never from request
    payloads or model arguments — so a Worker cannot point the digest-bound
    command at an arbitrary tree while the task-cwd binding stays intact.
    Fail-closed when the entry is absent (e.g. installed-wheel deployments
    without a scripts/ tree): the ci_wait card is rejected at acceptance.
    """
    import llm_loop

    entry = Path(llm_loop.__file__).resolve().parents[2] / "scripts" / "ci_terminal_wait.py"
    if not entry.is_file():
        raise ValueError("observer_entry_missing")
    return str(entry)


def ci_wait_spec(card: dict[str, Any]) -> dict[str, Any] | None:
    raw = card.get("ci_wait")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("invalid ci_wait")
    repo, pr, base, head = (raw.get(k) for k in ("repo", "pr", "base", "head"))
    timeout, interval = raw.get("timeout", 900), raw.get("interval", 120)
    if (not isinstance(repo, str) or not _REPO.fullmatch(repo)
            or any(p in (".", "..") for p in repo.split("/"))
            or type(pr) is not int or pr <= 0
            or not isinstance(base, str) or not _SHA.fullmatch(base)
            or not isinstance(head, str) or not _SHA.fullmatch(head)
            or type(timeout) is not int or not 1 <= timeout <= 1800
            or type(interval) is not int or not 60 <= interval <= 300):
        raise ValueError("invalid ci_wait identity or bounds")
    entry = _observer_entry()
    command = (f"python3 {shlex.quote(entry)} --repo {repo} --pr {pr} "
               f"--base {base} --head {head} --timeout {timeout} --interval {interval}")
    return {"repo": repo, "pr": pr, "base": base, "head": head, "timeout": timeout,
            "interval": interval, "command": command,
            "command_sha256": hashlib.sha256(command.encode()).hexdigest()}


def registration_callback(queue: Any, claim: dict[str, Any], generation: str) -> CIObserverRegistration | None:
    # review 第四轮 P2-3：message 非法 JSON/标量 → 不构造 callback（admission
    # 在 binding 之后不得因未验证载荷 abort）
    try:
        card = json.loads(str(claim.get("message") or "{}"))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(card, dict):
        return None
    spec = ci_wait_spec(card)
    if spec is None:
        return None

    def register(job_id: str, command: str, workspace: str) -> bool:
        if command != spec["command"]:
            return False  # unrelated Jobs do not consume the single CI registration
        queue.register_ci_wait(claim, generation, job_id, workspace, spec)
        return True

    return CIObserverRegistration(spec["command"], str(claim.get("workspace_scope") or ""), register)


def settle_ci_wait(queue: Any, item: dict[str, Any], registry: Any, scope: str) -> dict[str, Any]:
    wait = item.get("registered_ci_wait")
    if not isinstance(wait, dict) or item.get("resumed_job_id") or item.get("ci_wait_hold_reason"):
        return {"state": "not_pending"}
    if (not scope or not item.get("workspace_scope")
            or not queue.same_workspace_scope(scope, item["workspace_scope"])):
        return {"state": "hold", "reason": "workspace_mismatch"}
    job_id, sid = str(wait.get("job_id") or ""), str(item.get("session_id") or "")
    generation = str(item.get("accepted_run_generation") or "")
    if not job_id or not sid or not generation or not item.get("origin_operation_id"):
        return {"state": "hold", "reason": "missing_binding"}
    entry = registry.get(job_id)
    if entry is not None and not entry.completion_event.is_set() and time.time() < wait["expires_at"]:
        return {"state": "pending"}
    snap = registry.snapshot(job_id, session_id=sid)
    if (not snap or snap.get("session_id") != sid
            or snap.get("origin_run_generation") != generation
            or snap.get("origin_operation_id") != item["origin_operation_id"]
            or snap.get("command_sha256") != wait["command_sha256"]
            or not snap.get("workspace_root")
            or not queue.same_workspace_scope(scope, str(snap["workspace_root"]))):
        if time.time() >= wait["expires_at"]:
            queue.hold_ci_wait(item["queue_id"], job_id, generation, "job_binding_unverifiable")
        return {"state": "hold", "reason": "job_binding_unverifiable"}
    state = str(snap.get("state") or "")
    # review 第四轮 P2-4：Job 仍在 running 时不因 expires_at 过期而唤醒原
    # owner——observer 进程仍在跑，提前 resume 会与真实终态竞争；保持 pending
    # （事件驱动：completion_event/completion 后下次 settle 收敛）。
    if state == "running":
        return {"state": "pending"}
    code = snap.get("exit_code")
    outcome = "hold"
    if snap.get("cancel_requested") or state == "killed":
        queue.hold_ci_wait(item["queue_id"], job_id, generation, "job_cancelled")
        return {"state": "hold", "reason": "job_cancelled"}
    if (state in {"completed", "failed"} and snap.get("state_durable")
            and type(code) is int and code in (0, 1)):
        outcome = "terminal_observation"  # even exit0 is NOT CI qualification
    fields = {
        "kind": "ci_terminal_continuation", "authority": "ci_wake_hint_only",
        "merge_authorized": False, "observation": outcome,
        "job_id": job_id, "job_state": state, "exit_code": code,
        "repo": wait["repo"], "pr": wait["pr"], "base": wait["base"], "head": wait["head"],
        "message": "核对当前候选、Goal及真实CI回执后继续；失败/HOLD只处理异常，不授权合并。",
    }
    if outcome == "terminal_observation":
        # V13 candidate wiring (default OFF): appends a reconciliation dict
        # only when the trusted delivery path enabled it. The wake itself
        # stays a hint; merge_authorization stays False either way.
        try:
            reconciliation = reconcile_terminal_observation(
                wait, snap, operation_id=str(item["origin_operation_id"]), job_id=job_id)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            reconciliation = {"decision": "fail_closed",
                              "reason_code": "ci_receipt_incomplete",
                              "resume_handle": None, "run_ids": []}
        if reconciliation is not None:
            fields["reconciliation"] = reconciliation
    message = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    result = queue.mark_resumed_once(item["queue_id"], job_id, expected_generation=generation,
                                    continuation_message=message, require_ci_registration=True)
    return {"state": "queued" if result.get("marked") else "hold", **result}


def settle_pending_ci(queue: Any, registry: Any, scope: str, *, limit: int = 16,
                      cursor: str = "") -> tuple[list[str], str]:
    """Bounded round-robin on the existing fallback tick, no new polling.

    A long-running first page must not starve later terminal jobs. The cursor
    is only a scan hint; durable queue receipts still own all deduplication.
    """
    owners: list[str] = []
    items = sorted((item for item in queue.pending_ci_waits() if scope and item.get("workspace_scope")
                    and queue.same_workspace_scope(scope, item["workspace_scope"])),
                   key=lambda item: str(item.get("queue_id") or ""))
    if not items or limit <= 0:
        return owners, ""
    start = next((i for i, item in enumerate(items) if str(item.get("queue_id") or "") > cursor), 0)
    batch = (items[start:] + items[:start])[:limit]
    for item in batch:
        try:
            result = settle_ci_wait(queue, item, registry, scope)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            logger.warning("CI continuation observation failed for %s", item.get("queue_id"), exc_info=True)
            continue
        if result.get("marked"):
            owners.append(str(item["session_id"]))
    return owners, str(batch[-1].get("queue_id") or "")


def _parse_ci_receipt(snap_output: Any) -> dict[str, Any] | None:
    """Parse the observer process's own wake-hint receipt from tail output.

    The receipt lines are written only by scripts/ci_terminal_wait.py itself
    (its authority field is set there, never from request payloads). A
    malformed or absent tail yields None and the caller fails closed.
    """
    if not isinstance(snap_output, list):
        return None
    for raw in reversed(snap_output[-8:]):
        line = str(raw).strip()
        if not line.startswith("{"):
            continue
        try:
            receipt = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(receipt, dict) and receipt.get("authority") == "ci_wake_hint_only":
            return receipt
    return None


def reconcile_terminal_observation(
    wait: dict[str, Any], snap: Any, *, operation_id: str, job_id: str,
) -> dict[str, Any] | None:
    """V13 candidate wiring (default OFF): one observer receipt -> one reconciliation.

    Enabled only through the trusted V13 delivery path; until then this
    returns None and the wake message stays byte-identical to current
    behavior. The reconciliation is diagnostic context for the resumed
    owner: polling handles only, never a CI re-dispatch or a merge grant.
    """
    # In-function import so tests can monkeypatch the module constant.
    from llm_loop.tools.v13_ci_reconciliation import (
        V13_CI_RECONCILIATION_ENABLED,
        CiObservation,
        reconcile_ci_observation,
    )

    if not V13_CI_RECONCILIATION_ENABLED:
        return None
    receipt = _parse_ci_receipt(snap.get("output") if isinstance(snap, dict) else None)
    if receipt is None:
        return {"decision": "fail_closed", "reason_code": "ci_receipt_unavailable",
                "resume_handle": None, "run_ids": []}
    def _run_id(value: Any) -> int | None:
        # JSON object keys serialize to strings; the observer's in-memory
        # dict uses int run ids. Accept both, fail closed on anything else.
        if type(value) is int:
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return None

    state = str(receipt.get("state") or "")
    raw_workflows = receipt.get("workflows")
    # Narrow the receipt's workflow map into verified (run_id, conclusion)
    # pairs in one pass: any malformed entry fails the whole map closed.
    # scripts/ci_terminal_wait.py writes each entry as
    # {str(workflow_id): {"run_id": int, "conclusion": str}} — the run id
    # lives in the value, the map key is the workflow id. A legacy plain
    # string value (observer in-memory map, key=run id) stays compatible.
    workflow_pairs: list[tuple[int, str]] = []
    if isinstance(raw_workflows, dict) and raw_workflows:
        for key, value in raw_workflows.items():
            if isinstance(value, dict):
                entry_run_id = value.get("run_id")
                conclusion = value.get("conclusion")
                if type(entry_run_id) is int and isinstance(conclusion, str) and conclusion:
                    workflow_pairs.append((entry_run_id, conclusion))
                    continue
                workflow_pairs = []
                break
            run_key = _run_id(key)
            if run_key is None or not isinstance(value, str) or not value:
                workflow_pairs = []
                break
            workflow_pairs.append((run_key, value))
    if state == "terminal" and workflow_pairs:
        observation_state = (
            "success" if all(v == "success" for _, v in workflow_pairs) else "failure"
        )
        run_ids = sorted(run_key for run_key, _ in workflow_pairs)
        run_id = ",".join(str(k) for k in run_ids)
    elif state == "pending":
        observation_state, run_id, run_ids = "pending", "", []
    elif state in {"timeout", "superseded", "hold"}:
        observation_state, run_id, run_ids = "unknown", "", []
    else:
        return {"decision": "fail_closed", "reason_code": "ci_receipt_incomplete",
                "resume_handle": None, "run_ids": []}
    observation = CiObservation(
        run_id=run_id or str(job_id), job_id=str(job_id),
        observed_ref=str(receipt.get("pr") or ""),
        observed_commit=(str(receipt.get("head")) if receipt.get("head") else None),
        state=observation_state, operation_id=str(operation_id),
    )
    reconciliation = reconcile_ci_observation(
        observation,
        expected_ref=str(wait.get("pr")), expected_commit=str(wait.get("head")),
    )
    return {"decision": reconciliation.decision,
            "reason_code": reconciliation.reason_code,
            "resume_handle": reconciliation.resume_handle, "run_ids": run_ids}
