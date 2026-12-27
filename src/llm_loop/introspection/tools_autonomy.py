"""Autonomous Mandate tools (autonomy_grant / autonomy_revoke / autonomy_status).

``autonomy_grant`` is the only mint path and requires a genuine human ingress in
the current run, exactly like ``schedule(wake=true)``. Background, delegated and
sub-agent runs can never mint one. Revocation is reserved for the direct Web control.
Model-provided text cannot represent a human stop signal.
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
        "失败对策: 先 create_goal 建立活动 Goal；已有匹配授权时复用，不重复申请。"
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
    "description": "兼容旧调用，仅 Web 用户可直接撤销。模型不得调用，等待或返工保留授权。",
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
        "读取本会话自主授权事实（是否活动、已用/上限、到期、无进展计数）与交付授权包摘要"
        "（active/requested/expired 等；只读）。不替模型决定下一步；无授权时如实返回空。"
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

AUTONOMY_AUTHORIZE_TOOL_DEF: dict = {
    "name": "autonomy_authorize",
    "description": (
        "申请/查看一次性交付授权包（RULE-AI-39）：授权范围包含终端额外读写根与宿主文件、"
        "电脑操控写（app 白名单）、浏览器上传根/origin、本地合并 main/服务重启、任务中心计划自动确认。"
        "模型只能申请（action=request 生成待批 request，不生效）；批准只能由用户经宿主审批通道完成。"
        "需要当前会话活动 Goal + 有效 autonomy mandate + 真实用户 run；后台/委派/子代理拒绝。"
        "git_push 永不入包；EXEC_MODE/E6/敏感 app/review_required/独立审查不受影响。"
        "action=status 只读返回本会话授权包与待批申请。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["request", "status"]},
            "goal_id": {"type": "string", "description": "绑定 Goal id（可选；缺省当前会话活动 Goal）"},
            "capabilities": {
                "type": "object",
                "description": (
                    "请求能力对象，键仅允许 terminal/desktop/browser/local_integration/super_agent。"
                    "terminal: {extra_read_roots[], extra_write_roots[], host_files:[{path,mode}]}; "
                    "desktop: {write, apps[]}; browser: {upload_roots[], origins[]}; "
                    "local_integration: {merge_to_main, restart_services[]}; "
                    "super_agent: {auto_confirm_plan}"
                ),
            },
            "reason": {"type": "string", "description": "用户授权意图摘要（审计留痕）"},
            "expires_in_days": {
                "type": "number",
                "description": "授权包有效期（缺省 30，最大 90，且不超过 mandate 到期）",
            },
        },
        "required": ["action"],
    },
}

AUTONOMY_TOOL_DEFS = [
    AUTONOMY_GRANT_TOOL_DEF,
    AUTONOMY_REVOKE_TOOL_DEF,
    AUTONOMY_STATUS_TOOL_DEF,
    AUTONOMY_AUTHORIZE_TOOL_DEF,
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
        "任务图收口且终局证据门通过时程序自动写 complete；用户可在 Web 自主运行栏暂停或撤销。",
        "",
        "autonomy_grant",
    )


def run_autonomy_revoke(ctx: Any, host: Any, args: dict) -> ToolResult:
    # Model arguments (including reason or confirm) cannot attest user intent.
    return ToolResult(
        ToolResultStatus.FAILURE,
        "[autonomy_revoke] 模型无权撤销。临时等待保留授权，继续其他可执行任务。"
        "如需停止后续自主接续，请由用户在 Web 会话自主运行栏操作。",
        "",
        "autonomy_revoke",
    )


def _envelope_lines(host: Any, session_id: str) -> list[str]:
    try:
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

        store = DeliveryAuthorizationStore(str(host.audit_dir))
        records = store.list_for_session(session_id)
    except Exception as exc:  # noqa: BLE001 - 不可读不得伪装为空
        return [f"授权包: 不可读（{type(exc).__name__}: {exc}）"]
    if not records:
        return ["授权包: 无"]
    lines: list[str] = []
    for rec in records[-5:]:
        caps = ",".join(sorted((rec.get("capabilities") or {}).keys())) or "-"
        lines.append(
            f"授权包 {rec.get('envelope_id')} status={rec.get('effective_state')} "
            f"capabilities={caps} expires_at={rec.get('expires_at')}"
        )
    return lines


def run_autonomy_authorize(ctx: Any, host: Any, args: dict) -> ToolResult:
    name = "autonomy_authorize"
    audit = getattr(host, "audit_dir", None)
    if not audit:
        return ToolResult(ToolResultStatus.FAILURE, "[授权包不可用] audit_dir 未装配", "", name)
    action = str(args.get("action") or "").strip().lower()
    session_id = str(current_session_id.get() or "")
    if action == "status":
        if not session_id:
            return ToolResult(ToolResultStatus.FAILURE, "[autonomy_authorize] 无当前会话", "", name)
        lines = _envelope_lines(host, session_id)
        return ToolResult(ToolResultStatus.SUCCESS, "\n".join(lines), "", name)
    if action != "request":
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] action 仅支持 request/status", "", name)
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
            "[autonomy_authorize] 授权包申请只能由当前真实用户输入绑定的同会话 run 发起；"
            "后台/委派/子代理一律拒绝。",
            "",
            name,
        )
    try:
        from llm_loop.introspection.goal import GoalStore

        goal = GoalStore(str(audit)).get(prefer_session_id=session_id, strict_session=True)
    except Exception as exc:  # noqa: BLE001
        return ToolResult(ToolResultStatus.ERROR, f"[autonomy_authorize] Goal 账本不可读: {type(exc).__name__}", "", name)
    if not isinstance(goal, dict) or str(goal.get("status") or "") != "active":
        return ToolResult(ToolResultStatus.FAILURE, "[autonomy_authorize] 当前会话没有活动 Goal", "", name)
    gid = str(goal.get("id") or "")
    requested_goal = str(args.get("goal_id") or "").strip()
    if requested_goal and requested_goal != gid:
        return ToolResult(ToolResultStatus.FAILURE, f"[autonomy_authorize] goal_id={requested_goal} 不是当前活动 Goal（{gid}）", "", name)
    generation = GoalStore.generation_of(goal)
    try:
        mandate = AutonomyMandateStore(str(audit)).latest(session_id, gid, generation)
    except (AutonomyLedgerError, OSError) as exc:
        return ToolResult(ToolResultStatus.ERROR, f"[autonomy_authorize] 授权账本不可读: {type(exc).__name__}", "", name)
    if not mandate or effective_status(mandate) != "active":
        return ToolResult(
            ToolResultStatus.FAILURE,
            "[autonomy_authorize] 需要当前 Goal 的有效 autonomy mandate；先调用 autonomy_grant。",
            "",
            name,
        )
    capabilities = args.get("capabilities")
    if not isinstance(capabilities, dict):
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] capabilities 须为对象", "", name)
    try:
        from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

        rec = DeliveryAuthorizationStore(str(audit)).request(
            session_id=session_id,
            goal_id=gid,
            goal_generation=generation,
            mandate_id=str(mandate.get("mandate_id") or ""),
            capabilities=capabilities,
            reason=str(args.get("reason") or "").strip(),
            expires_in_days=(
                float(args["expires_in_days"]) if args.get("expires_in_days") is not None else None
            ),
        )
    except (ValueError, OSError) as exc:
        return ToolResult(ToolResultStatus.FAILURE, f"[autonomy_authorize] 申请拒绝: {exc}", "", name)
    caps = ",".join(sorted(rec["capabilities"].keys()))
    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[授权申请已提交·待用户批准] request_id={rec['envelope_id']} status=requested "
        f"capabilities={caps} expires_at={rec['expires_at']}\n"
        "当前未生效：模型不能自批；需用户在 Web/CLI 审批通道一次批准后才变为 active。"
        "批准前先做默认权限内的可推进事项，不重复申请。",
        "",
        name,
    )


def run_autonomy_status(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(host)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[自主授权不可用] audit_dir 未装配", "", "autonomy_status")
    session_id = str(current_session_id.get() or "")
    try:
        active = store.latest(session_id) if session_id else None
    except (AutonomyLedgerError, OSError) as exc:
        return ToolResult(
            ToolResultStatus.ERROR,
            f"[autonomy_status] 授权账本不可读: {type(exc).__name__}: {exc}",
            "",
            "autonomy_status",
        )
    env_lines = _envelope_lines(host, session_id)
    if active is None:
        return ToolResult(
            ToolResultStatus.SUCCESS,
            "[autonomy_status] 本会话没有活动自主授权。\n" + "\n".join(env_lines),
            "",
            "autonomy_status",
        )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        "[autonomy_status] " + _facts_line(active)
        + (" 自主接续已暂停" if active.get("paused") and effective_status(active) == "active" else "")
        + "\n"
        + "\n".join(env_lines),
        "",
        "autonomy_status",
    )
