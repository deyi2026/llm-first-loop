"""Bounded review-recovery surface for one signed closing Lane (V13 P0).

``ReviewContinuationExecution`` authorizes resuming review and the exact
Host-approved local delivery, and denies everything else with
``task_review_only`` — including R9 admission, R9 status and any reclaim. That
is how a Lane frozen into ``verifying`` deadlocked once the review environment
turned out to be unusable: the frozen Lane could neither be reviewed, nor
reworked, nor reclaimed.

This module adds a **narrow** recovery surface on top of that denial. It never
grants a general shell, arbitrary writes, pushes, merges, or a second Lane:

* ``review_admission`` status/history — read-only observation of R9 records.
* ``review_admission`` start/resume — only the pinned official R9 gate command,
  only inside this Lane's own worktree, only for probe-backed kinds, and only
  when the Host review authority can still resolve its pinned probe.
* ``lane_update`` rework — only ``verifying → active`` for this Lane, only with
  the current CAS version, only when no obligation is unsettled.
* ``lane_close`` terminal reclaim — only ``closed``/``abandoned`` for this Lane,
  with a non-empty reason, the current CAS version and no unsettled obligation.

Identity, lease validity (expiry / revocation) and Lane CAS are **not**
re-implemented here: the existing review authorization is re-entered first, so
every existing gate still applies and nothing is widened by duplication.
After this Run's own provable rework (``verifying → active`` through this
surface: same owner and Goal, same candidate head, one CAS version) the Run
keeps its read-only progress, settlement and coordination entries plus the
read-only R9 records. Frozen-candidate entries (R9 start/resume, rework,
terminal reclaim) and every shell, write and delivery call stay denied; the
existing review authorization is still re-entered first, so nothing is widened
by duplication.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from llm_loop.tools.review_continuation import reworked_review_cas
from llm_loop.tools.task_execution import TaskExecutionError

# Re-entering the existing review authorization with a tool it always allows
# re-runs session binding, task-state validation, lease discovery (expiry and
# revocation included) and the Lane CAS check before anything below is decided.
_IDENTITY_PROBE_TOOL = "get_tool_schema"

_OFFICIAL_R9_GATE_COMMAND = "bash scripts/ci_gate.sh"
_PROBE_KINDS = frozenset({"full_test", "git_push"})
_READONLY_R9_ACTIONS = frozenset({"status", "history"})
_START_R9_ACTIONS = frozenset({"start", "resume"})
_START_KEYS = frozenset({"action", "kind", "workdir", "command", "target_name"})
_REWORK_KEYS = frozenset({"lane_id", "expected_version", "status"})
_CLOSE_KEYS = frozenset({"lane_id", "expected_version", "status", "reason"})
_RECLAIM_STATUSES = frozenset({"closed", "abandoned"})

# 只读进度与协调面：审阅态 Run 必须能看见自己卡在哪（队列/合并门/协调/证据），
# 否则一个冻结或卡在 merging 的 Lane 既无法自查也无法正式求助。全部为零副作用
# 读取工具；任何写/执行类工具（shell、文件写、受管提交、开 lane、发布、部署、
# 子代理派发）一律不在此列，继续按 task_review_only 拒绝。
_READONLY_RECOVERY_TOOLS = frozenset(
    {
        "get_tool_schema",
        "read_file",
        "search_files",
        "get_goal",
        "task_frontier",
        "task_get",
        "lane_queue_status",
        "lane_merge_advice",
        "lane_gate_check",
        "coordination_status",
        "help_inbox",
        "verify_path_scope",
        "list_evidence",
        "read_evidence",
        "search_evidence",
    }
)
# 唯一的协调写入口：L3 协助请求。必须带本 lane 的精确 lane_id（可归因、不可冒充
# 他人 lane），且只接受 help_request 自身字段。
_HELP_KEYS = frozenset(
    {"topic", "body", "need", "to_session", "lane_id", "goal_id", "deadline", "wake"}
)


def _deny(reason: str) -> TaskExecutionError:
    return TaskExecutionError(reason)


def _unsettled(obligations: Callable[[], Any] | None) -> bool:
    """No proof of an empty obligation set means unsettled (fail-closed)."""
    if obligations is None:
        return True
    try:
        rows = obligations()
    except Exception as exc:  # noqa: BLE001 — 事实源故障不得被当成"无未结算"
        raise _deny("task_recovery_obligations_unavailable") from exc
    if not isinstance(rows, (list, tuple)):
        raise _deny("task_recovery_obligations_unavailable")
    return bool(rows)


def _require_cas(lane: dict, args: dict) -> None:
    expected = args.get("expected_version")
    if type(expected) is not int or expected != lane.get("version"):
        raise _deny("task_recovery_cas_conflict")


def _authorize_r9(lane: dict, args: dict, admission: Any) -> None:
    action = str(args.get("action") or "")
    if action in _READONLY_R9_ACTIONS:
        if action == "status" and not str(args.get("child_id") or "").strip():
            raise _deny("task_recovery_scope_denied")
        return
    if action not in _START_R9_ACTIONS:
        raise _deny("task_recovery_scope_denied")
    if set(args) - _START_KEYS:
        raise _deny("task_recovery_scope_denied")
    if str(args.get("kind") or "") not in _PROBE_KINDS:
        raise _deny("task_recovery_scope_denied")
    if str(args.get("command") or "").strip() != _OFFICIAL_R9_GATE_COMMAND:
        raise _deny("task_recovery_scope_denied")
    worktree = str(lane.get("worktree") or "")
    declared = str(args.get("workdir") or "")
    if not worktree or not declared:
        raise _deny("task_recovery_scope_denied")
    try:
        if os.path.realpath(declared) != os.path.realpath(worktree):
            raise _deny("task_recovery_scope_denied")
    except OSError as exc:
        raise _deny("task_recovery_scope_denied") from exc
    selector = getattr(admission, "preflight_args", None)
    if not callable(selector):
        raise _deny("task_recovery_r9_unavailable")
    try:
        pinned = selector(
            {
                "action": action,
                "kind": str(args.get("kind") or ""),
                "workdir": declared,
                "command": _OFFICIAL_R9_GATE_COMMAND,
            }
        )
    except Exception as exc:  # noqa: BLE001 — 探针/node 不可解析即环境不可用
        raise _deny("task_recovery_r9_unavailable") from exc
    if pinned is None:
        raise _deny("task_recovery_r9_unavailable")


def _authorize_rework(
    lane: dict, args: dict, obligations: Callable[[], Any] | None
) -> None:
    if set(args) - _REWORK_KEYS:
        raise _deny("task_recovery_scope_denied")
    if args.get("lane_id") != lane.get("lane_id"):
        raise _deny("task_recovery_scope_denied")
    if str(args.get("status") or "") != "active":
        raise _deny("task_recovery_scope_denied")
    if str(lane.get("status") or "") != "verifying":
        raise _deny("task_recovery_scope_denied")
    _require_cas(lane, args)
    if _unsettled(obligations):
        raise _deny("task_recovery_unsettled_obligations")


def _authorize_reclaim(
    lane: dict, args: dict, obligations: Callable[[], Any] | None
) -> None:
    if set(args) - _CLOSE_KEYS:
        raise _deny("task_recovery_scope_denied")
    if args.get("lane_id") != lane.get("lane_id"):
        raise _deny("task_recovery_scope_denied")
    if str(args.get("status") or "") not in _RECLAIM_STATUSES:
        raise _deny("task_recovery_scope_denied")
    if not str(args.get("reason") or "").strip():
        raise _deny("task_recovery_scope_denied")
    _require_cas(lane, args)
    if _unsettled(obligations):
        raise _deny("task_recovery_unsettled_obligations")


def _authorize_help(lane: dict, args: dict) -> None:
    """唯一协调写：必须带本 lane 的精确 lane_id，且只接受 help_request 自身字段。"""
    if set(args) - _HELP_KEYS:
        raise _deny("task_recovery_scope_denied")
    if args.get("lane_id") != lane.get("lane_id"):
        raise _deny("task_recovery_scope_denied")
    if not str(args.get("topic") or "").strip() or not str(args.get("body") or "").strip():
        raise _deny("task_recovery_scope_denied")


def authorize_recovery_tool(
    execution: Any,
    name: str,
    args: dict,
    *,
    admission: Any = None,
    obligations: Callable[[], Any] | None = None,
) -> None:
    """Authorize one bounded recovery call; raise ``TaskExecutionError`` otherwise.

    Call this only after the existing review authorization denied the call with
    ``task_review_only`` — any other denial (identity, lease, Lane CAS) must keep
    propagating unchanged.
    """
    execution.authorize_review_tool(_IDENTITY_PROBE_TOOL, {})

    lane = execution.lanes.get(execution.lane_id)
    closing = reworked_review_cas(execution, lane) is None
    if closing and (
        not lane
        or lane.get("status") not in ("verifying", "merging")
        or lane.get("owner_session_id") != execution.owner_session_id
        or lane.get("goal_id") != execution.goal_id
        or (lane.get("version"), lane.get("head_sha")) != execution.git_cas
    ):
        raise _deny("task_lane_cas_conflict")

    if name in _READONLY_RECOVERY_TOOLS:
        return
    if name == "help_request":
        _authorize_help(lane, args)
        return
    if name == "review_admission":
        if not closing and str(args.get("action") or "") in _START_R9_ACTIONS:
            # Starting a Host reviewer needs a frozen candidate, not a rework.
            raise _deny("task_recovery_scope_denied")
        _authorize_r9(lane, args, admission)
        return
    if name == "lane_update":
        _authorize_rework(lane, args, obligations)
        return
    if name == "lane_close":
        if not closing:
            # Terminal reclaim is the escape hatch of a frozen Lane, not a rework.
            raise _deny("task_recovery_scope_denied")
        _authorize_reclaim(lane, args, obligations)
        return
    raise _deny("task_review_only")
