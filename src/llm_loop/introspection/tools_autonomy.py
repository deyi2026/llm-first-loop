"""Autonomous Mandate tools (autonomy_grant / autonomy_revoke / autonomy_status).

``autonomy_grant`` is the only mint path and requires a genuine human ingress in
the current run, exactly like ``schedule(wake=true)``. Background, delegated and
sub-agent runs can never mint one. Revocation and status are safe in any run of
the owning session: they never widen authority.
"""

from __future__ import annotations

from typing import Any

from llm_loop.core.autonomy_mandate import (
    DEFAULT_EXPIRY_DAYS,
    DEFAULT_MAX_ROUNDS_PER_RUN,
    DEFAULT_MAX_RUNS,
    MAX_EXPIRY_DAYS,
    MAX_ROUNDS_PER_RUN_HARD,
    MAX_RUNS_HARD,
    NO_PROGRESS_LIMIT,
    AutonomyLedgerError,
    AutonomyMandateStore,
    effective_status,
)
from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_session_id,
    current_ingress_token,
)

AUTONOMY_GRANT_TOOL_DEF: dict = {
    "name": "autonomy_grant",
    "description": (
        "把用户「一次下达最终目标后自主执行到交付」的意图登记为有界 durable 自主授权"
        "（Autonomous Mandate）。何时用: 用户明确要求全程自主推进、不要停下来问常规决策、"
        "不要等待用户发送继续时，在当前真人 run 内调用一次；之后 run 结束而 Goal 仍未收口时，"
        "程序会自动接续新 run（不重放已结算工具、不刷新原预算），直到任务图收口并通过终局证据门"
        "（届时程序自动写 complete）或授权耗尽/撤销/无进展熔断。"
        "授权边界: 只能由当前真实用户输入的同会话 run 签发；后台/委派/子代理 run 一律拒绝。"
        "有界: max_runs≤200、max_rounds_per_run≤500、expires_in_days≤90、连续无进展即停。"
        "何时不用: 用户未要求自主执行，或只需一次 run 就能完成的任务。"
        "失败对策: 先 create_goal 建立活动 Goal；已有活动授权时先 autonomy_revoke 再重签。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {
                "type": "string",
                "description": "绑定的 Goal id（可选；缺省取当前会话的活动 Goal，不得猜）",
            },
            "max_runs": {
                "type": "integer",
                "description": f"自动接续 run 次数上限（1..{MAX_RUNS_HARD}，缺省 {DEFAULT_MAX_RUNS}）",
            },
            "max_rounds_per_run": {
                "type": "integer",
                "description": (
                    f"每个接续 run 的轮次预算（1..{MAX_ROUNDS_PER_RUN_HARD}，"
                    f"缺省 {DEFAULT_MAX_ROUNDS_PER_RUN}）"
                ),
            },
            "expires_in_days": {
                "type": "number",
                "description": f"授权有效期天数（(0, {MAX_EXPIRY_DAYS}]，缺省 {DEFAULT_EXPIRY_DAYS}）",
            },
            "reason": {
                "type": "string",
                "description": "用户授权依据的原文要点（仅审计留痕，不构成授权）",
            },
        },
        "required": [],
    },
}

AUTONOMY_REVOKE_TOOL_DEF: dict = {
    "name": "autonomy_revoke",
    "description": (
        "撤销本会话的自主授权（Autonomous Mandate）。何时用: 用户要求停止自主接续、"
        "方向变更、或发现授权不再适用时。撤销后不再自动接续新 run；已接续的 run 不受影响。"
        "同会话任何 run 均可撤销（撤销只收紧权限）。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "mandate_id": {"type": "string", "description": "授权 id（可选；缺省撤销本会话活动授权）"},
            "reason": {"type": "string", "description": "撤销理由（审计留痕）"},
        },
        "required": [],
    },
}

AUTONOMY_STATUS_TOOL_DEF: dict = {
    "name": "autonomy_status",
    "description": (
        "读取本会话自主授权事实（是否活动、已用/上限、到期、无进展计数）。只返回已记录事实，"
        "不替模型决定下一步；无授权时如实返回空。"
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

AUTONOMY_TOOL_DEFS = [
    AUTONOMY_GRANT_TOOL_DEF,
    AUTONOMY_REVOKE_TOOL_DEF,
    AUTONOMY_STATUS_TOOL_DEF,
]


def _store(host: Any) -> AutonomyMandateStore | None:
    audit_dir = getattr(host, "audit_dir", None)
    if not audit_dir:
        return None
    return AutonomyMandateStore(str(audit_dir))


def _facts_line(record: dict[str, Any]) -> str:
    return (
        f"mandate_id={record.get('mandate_id')} goal_id={record.get('goal_id')} "
        f"status={effective_status(record)} runs_used={record.get('runs_used')}/"
        f"{record.get('max_runs')} max_rounds_per_run={record.get('max_rounds_per_run')} "
        f"no_progress={record.get('no_progress_streak')}/{record.get('no_progress_limit')} "
        f"expires_at={record.get('expires_at')}"
    )


def run_autonomy_grant(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(host)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[自主授权不可用] audit_dir 未装配", "", "autonomy_grant")
    session_id = str(current_session_id.get() or "")
    ingress = current_ingress_token.get()
    ingress_session = str(current_ingress_session_id.get() or "")
    if (
        not session_id
        or ingress is None
        or ingress_session != session_id
        or bool(getattr(ingress, "delegated", True))
    ):
        return ToolResult(
            ToolResultStatus.UNAUTHORIZED,
            "[autonomy_grant] 自主授权只能由当前真实用户输入绑定的同会话 run 签发；"
            "后台/委派/子代理/无 ingress 上下文一律拒绝。",
            "",
            "autonomy_grant",
        )
    try:
        from llm_loop.introspection.goal import GoalStore

        goal = GoalStore(str(host.audit_dir)).get(prefer_session_id=session_id, strict_session=True)
    except Exception as exc:  # noqa: BLE001 — 账本不可读即不得签发
        return ToolResult(
            ToolResultStatus.ERROR,
            f"[autonomy_grant] Goal 账本不可读，未签发: {type(exc).__name__}",
            "",
            "autonomy_grant",
        )
    if not isinstance(goal, dict) or str(goal.get("status") or "") != "active":
        return ToolResult(
            ToolResultStatus.FAILURE,
            "[autonomy_grant] 当前会话没有活动 Goal；先 create_goal 再签发自主授权。",
            "",
            "autonomy_grant",
        )
    goal_id = str(goal.get("id") or "")
    requested = str(args.get("goal_id") or "").strip()
    if requested and requested != goal_id:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[autonomy_grant] goal_id={requested} 不是当前会话的活动 Goal（{goal_id}）；不代填。",
            "",
            "autonomy_grant",
        )
    try:
        record = store.issue(
            session_id=session_id,
            goal_id=goal_id,
            goal_generation=str(GoalStore.generation_of(goal)),
            issuer={
                "channel": str(getattr(ingress, "channel", "") or ""),
                "entry": str(getattr(ingress, "entry", "") or ""),
                "human": True,
            },
            max_runs=int(args.get("max_runs") or DEFAULT_MAX_RUNS),
            max_rounds_per_run=int(args.get("max_rounds_per_run") or DEFAULT_MAX_ROUNDS_PER_RUN),
            expires_in_days=float(args.get("expires_in_days") or DEFAULT_EXPIRY_DAYS),
            no_progress_limit=NO_PROGRESS_LIMIT,
        )
    except (ValueError, AutonomyLedgerError, OSError) as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[autonomy_grant] 签发拒绝: {exc}",
            "",
            "autonomy_grant",
        )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        "[自主授权已签发] " + _facts_line(record)
        + "\n效果: 本 Goal 未收口时 run 结束将自动接续（不重放已结算工具、不刷新原预算）；"
        "任务图收口且终局证据门通过时程序自动写 complete；可随时 autonomy_revoke。",
        "",
        "autonomy_grant",
    )


def run_autonomy_revoke(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(host)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[自主授权不可用] audit_dir 未装配", "", "autonomy_revoke")
    session_id = str(current_session_id.get() or "")
    if not session_id:
        return ToolResult(ToolResultStatus.FAILURE, "[autonomy_revoke] 无当前会话", "", "autonomy_revoke")
    mandate_id = str(args.get("mandate_id") or "").strip()
    try:
        if not mandate_id:
            active = store.active_for_session(session_id)
            if active is None:
                return ToolResult(
                    ToolResultStatus.SUCCESS,
                    "[autonomy_revoke] 本会话没有活动自主授权（幂等，无需撤销）。",
                    "",
                    "autonomy_revoke",
                )
            mandate_id = str(active.get("mandate_id") or "")
        current = store.get(mandate_id)
        if current is None or str(current.get("session_id") or "") != session_id:
            return ToolResult(
                ToolResultStatus.FAILURE,
                f"[autonomy_revoke] 授权 {mandate_id} 不属于本会话，未撤销。",
                "",
                "autonomy_revoke",
            )
        record = store.revoke(mandate_id, reason=str(args.get("reason") or "revoked_by_model"))
    except (KeyError, AutonomyLedgerError, OSError) as exc:
        return ToolResult(
            ToolResultStatus.ERROR,
            f"[autonomy_revoke] 撤销失败: {type(exc).__name__}: {exc}",
            "",
            "autonomy_revoke",
        )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        "[自主授权已撤销] " + _facts_line(record),
        "",
        "autonomy_revoke",
    )


def run_autonomy_status(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(host)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[自主授权不可用] audit_dir 未装配", "", "autonomy_status")
    session_id = str(current_session_id.get() or "")
    try:
        active = store.active_for_session(session_id) if session_id else None
    except (AutonomyLedgerError, OSError) as exc:
        return ToolResult(
            ToolResultStatus.ERROR,
            f"[autonomy_status] 授权账本不可读: {type(exc).__name__}: {exc}",
            "",
            "autonomy_status",
        )
    if active is None:
        return ToolResult(
            ToolResultStatus.SUCCESS,
            "[autonomy_status] 本会话没有活动自主授权。",
            "",
            "autonomy_status",
        )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        "[autonomy_status] " + _facts_line(active),
        "",
        "autonomy_status",
    )
