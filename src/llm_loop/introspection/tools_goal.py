"""任务级 Goal 工具实现（EVO-20260824-3cd4d74b，MCP Console Goal workflow 借鉴）.

4 个工具:
- create_goal: 创建任务目标（active；有界推进起点）
- checkpoint_goal: 里程碑 checkpoint（四要素: What/Evidence/Path/Next；5 实质工具调用后或交接/回合结束前）
- get_goal: 获取当前目标 + 最近 checkpoints（恢复 handoff 上下文）
- update_goal: complete/blocked 状态流转（blocked 仅严格条件: 外部阻塞/安全边界/等人工）

单一数据源: 落盘 audit_dir/goals.jsonl（每轮 event_logs 已自动记录工具调用，不另起持久化）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.introspection.goal import (
    GoalStore,
    GoalStoreCorruptionError,
    GoalVersionConflictError,
)
from llm_loop.introspection.goal_gates import (
    archive_gate,
    commit_goal_completion,
    complete_gate_with_proof,
)
from llm_loop.timekeeping import system_local_now

CREATE_GOAL_TOOL_DEF: dict = {
    "name": "create_goal",
    "description": (
        "创建任务级目标（任务状态机起点，EVO-20260824-3cd4d74b）。何时用: 接到长任务"
        "（深度审计/分析/推进类）需跨会话/跨模型持续追踪进度时。有界推进: 目标为里程碑"
        "收敛式，禁止'永不结束对话'语义；遇成本/方向/安全边界应暂停等人工确认。"
        "何时不用: 简单一次性任务。失败对策: objective 必填，缺失会如实返回。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "objective": {"type": "string", "description": "任务目标（完整目标描述）"},
            "session_id": {"type": "string", "description": "当前会话 id（可选，自动补）"},
            "spec_change_ref": {
                "type": "string",
                "description": (
                    "本 Goal 吸收的 spec 变更源（EVO-20261002-daa84575，可选）。格式: "
                    ".codeartsdoer/specs/<id>/ 目录路径。声明后 complete 须带 spec_archive "
                    "（归档清单或不适用声明），否则 BLOCKED spec_archive_missing。"
                    "何时用: 本 Goal 将把某 spec 变更吸收进 docs/ 时。"
                    "何时不用: 纯分析/无 spec 交互任务（可不声明或 complete 时声明不适用）。"
                ),
            },
        },
        "required": ["objective"],
    },
}

CHECKPOINT_GOAL_TOOL_DEF: dict = {
    "name": "checkpoint_goal",
    "description": (
        "任务里程碑 checkpoint（四要素，EVO-20260824-3cd4d74b）。何时用: 每个有意义里程碑"
        "（重要发现/决策/实质编辑/验证结果/阻塞状态变化）后；交接/模型切换/回合结束前；"
        "距上次 checkpoint 已 5 个实质工具调用。四要素: what（本里程碑变化）/ evidence"
        "（权威证据）/ path（影响路径或外部状态）/ next（确切下一步）。checkpoint 复用"
        "audit 单一数据源，不双写。可选 decision 记录 RULE-AI-39 决策（kind=routine/material/"
        "boundary；含 question/options/chosen/reason/reversible/basis_refs/needs_human）。"
        "何时不用: 无实质变化时。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "目标 id（get_goal 返回）"},
            "expected_version": {
                "type": "integer",
                "description": (
                    "乐观并发版本号（DESIGN-20261101 L4，可选）。传 get_goal 回执的"
                    " 版本 值；与当前不一致时写入被拒绝（stale_version），防止跨会话覆盖。"
                    "何时不用: 单会话串行写入可省略。"
                ),
            },
            "what": {"type": "string", "description": "本里程碑变化（What）"},
            "evidence": {"type": "string", "description": "权威证据（Evidence，工具回执/文件路径/状态）"},
            "path": {"type": "string", "description": "影响路径或外部状态（Path）"},
            "next": {"type": "string", "description": "确切下一步（Next）"},
            "reason": {"type": "string", "description": "跨会话申请理由（仅审计，不构成授权）"},
            "cross_session": {
                "type": "boolean",
                "description": (
                    "跨会话写入意图（可选）。本版本不会因 cross_session/reason/evidence_refs"
                    " 由模型自报而授权；请由 Goal owner 会话写入，或等待受管委派实现。"
                ),
            },
            "evidence_refs": {
                "type": "array",
                "items": {"type": "string"},
                "description": "关联证据引用（非授权证明，不能单独取得跨会话写权限）",
            },
            "decision": {
                "type": "object",
                "description": (
                    "可选 RULE-AI-39 决策记录。routine=授权内常规；material=授权内重要，"
                    "记录选项/所选/理由/可逆性/证据；boundary=需人工边界，needs_human=true，"
                    "并给出最优建议与最小人工动作。"
                ),
                "properties": {
                    "kind": {"type": "string", "enum": ["routine", "material", "boundary"]},
                    "question": {"type": "string"},
                    "options": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "tradeoff": {"type": "string"},
                            },
                            "required": ["label"],
                            "additionalProperties": False,
                        },
                    },
                    "chosen": {"type": "string"},
                    "reason": {"type": "string"},
                    "reversible": {"type": "boolean"},
                    "basis_refs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "evidence:// 引用（可选，最多 8 条）",
                    },
                    "needs_human": {"type": "boolean"},
                },
                "required": ["kind", "question", "chosen", "reason"],
                "additionalProperties": False,
            },
            "requirements_scope": {
                "type": "object",
                "description": (
                    "可选：由Goal owner用expected_version CAS一次性绑定已批准REQ设计。"
                    "需精确docs/design路径与SHA256，绑定后不可撤销/替换；旧Goal无此项不受影响。"
                ),
                "properties": {
                    "design_path": {"type": "string"},
                    "design_sha256": {"type": "string"},
                },
                "required": ["design_path", "design_sha256"],
                "additionalProperties": False,
            },
        },
        "required": ["goal_id", "what"],
    },
}

GET_GOAL_TOOL_DEF: dict = {
    "name": "get_goal",
    "description": (
        "读取 durable Goal 事实源：当前活动目标 + 最近 checkpoints。适用于用户明确继续/恢复"
        "持久任务、模型切换/交接后确认当前 Goal，或已知 goal_id 需要读取。只返回已记录事实，"
        "不替模型决定下一步；具体 task 状态与可执行 frontier 用 task_frontier。无活动 Goal 时返回空。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "目标 id（可选；缺省返回最近 active 或最近一条）"},
        },
    },
}

UPDATE_GOAL_TOOL_DEF: dict = {
    "name": "update_goal",
    "description": (
        "更新任务目标状态（EVO-20260824-3cd4d74b；终局证据门 EVO-20260923-6bcc4880；"
        "spec 归档门 EVO-20261002-daa84575）。"
        "status=complete 仅当全部需求已用当前证据验证: 程序级强制——任务图 open 任务须清零、"
        "evidence_required 任务须 evidence verified；无 done 任务依托（空任务图）时须自报"
        " evidence_refs 并通过真实性校验，否则 BLOCKED 拒绝书写；goal 声明 spec_change_ref"
        " 时另须 spec_archive 归档清单或不适用声明（机械核验引用真实性）。"
        "status=blocked 仅当严格"
        "阻塞条件实际满足（外部阻塞/安全边界/等人工），blocked 不走证据门。"
        "status=archived 仅允许自 blocked 迁入（归档出口，结束跟踪，不代表交付成功）："
        "须非空 reason 作为归档依据；不走 complete 证据门/spec_archive/REQ 门；"
        "active/complete 不可归档。"
        "何时不用: 目标仍 active 推进中。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "目标 id"},
            "expected_version": {
                "type": "integer",
                "description": (
                    "乐观并发版本号（DESIGN-20261101 L4，可选）：与 get_goal 回执的 版本 不一致时"
                    "拒绝写入并返回 stale_version。跨会话/恢复后接管场景建议总是携带。"
                ),
            },
            "status": {"type": "string", "enum": ["complete", "blocked", "archived"], "description": "新状态"},
            "reason": {"type": "string", "description": "blocked 理由 / archived 归档依据（非空）/ complete 验证摘要（可选）"},
            "cross_session": {
                "type": "boolean",
                "description": (
                    "跨会话写入意图（可选）。模型自报的 reason/evidence_refs 不是"
                    "可信授权；其他会话不能直接修改 Goal，请由 owner 会话处理。"
                ),
            },
            "evidence_refs": {
                "type": "array",
                "items": {"type": "string"},
                "description": "终局证据引用（可选；空任务图 complete 时必填，evidence:// 引用，"
                "须过 TaskEvidenceVerifier 真实性校验）",
            },
            "spec_archive": {
                "type": "object",
                "description": (
                    "spec 吸收归档声明（EVO-20261002-daa84575，可选；goal 声明"
                    " spec_change_ref 时 complete 必填）。两种形态二选一: 归档清单 "
                    "{result_doc: 结果清单路径或 evidence:// 引用, merged_docs: "
                    "[吸收后的 docs/ 路径...]}（机械核验引用真实性，不判语义）; "
                    "显式不适用 {applicable: false, reason: 纯分析类 Goal 等}"
                ),
                "properties": {
                    "result_doc": {"type": "string", "description": "结果清单路径或 evidence:// 引用"},
                    "merged_docs": {"type": "array", "items": {"type": "string"}, "description": "吸收后的文档路径"},
                    "applicable": {"type": "boolean", "description": "false = 显式不适用"},
                    "reason": {"type": "string", "description": "不适用理由（applicable=false 时必填）"},
                },
            },
        },
        "required": ["goal_id", "status"],
    },
}

COORDINATION_STATUS_TOOL_DEF: dict = {
    "name": "coordination_status",
    "description": (
        "跨会话只读协调视图（DESIGN-20261101 §4.4）。何时用: 恢复会话/接管前先看清"
        "「谁在推进哪个 goal、各 goal 的 open 任务与最近 checkpoint、running 子代理/后台任务、"
        "最近落账的事件」，避免重复推进或跨会话覆盖。回执含 goals/sessions/running/"
        "recent_events 与 degraded（未接线或读不到的数据源如实列出，不伪造空值）。"
        "两段口径不同，别混用: running 只含本进程内存态（跨进程/重启后不可见，回执带"
        " observed_at），children 只按 owner session 归属（children_scope=owner_session）；"
        "recent_events 读审计流，workspace-wide、默认近 30 分钟窗口 + 字节上限兜底"
        "（触顶标 truncated，coverage_s=真实覆盖跨度，session_id 缺失行 attributed=false）。"
        "recent_events=0 只代表窗口内无事件，不等于系统没动过。"
        "他人会话只出脱敏行与计数。何时不用: 只看单个 goal"
        "用 get_goal；推进任务用 task_frontier。本工具零写、不改任何状态。"
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "window_hours": {
                "type": "integer",
                "description": "回看窗口（小时，默认 0=不限窗口；传 24 等值可只看近期）",
            },
            "only_in_flight": {
                "type": "boolean",
                "description": "只看仍在进行（status=active）的 goal（默认 true）",
            },
        },
        "required": [],
    },
}


GOAL_TOOL_DEFS = [
    CREATE_GOAL_TOOL_DEF,
    CHECKPOINT_GOAL_TOOL_DEF,
    GET_GOAL_TOOL_DEF,
    UPDATE_GOAL_TOOL_DEF,
    COORDINATION_STATUS_TOOL_DEF,
]


def _store(ctx: Any, audit_dir: str | None) -> GoalStore | None:
    """从 audit_dir 构建 GoalStore（无目录/不可写返回 None，fail-open）."""
    if not audit_dir:
        return None
    try:
        return GoalStore(audit_dir)
    except OSError:
        return None


def _parse_spec_archive_declaration(decl: Any) -> dict:
    """EVO-20261002-daa84575 §3: 解析 spec_archive 声明形态（机械边界: 只认形态，不判语义）.

    两种合法形态:
    - 归档清单: result_doc + merged_docs（均非空）;
    - 显式不适用: applicable=false + 非空 reason（留痕）.
    非法形态抛 ValueError。返回归一化记录（含 recorded_at）。
    """
    if not isinstance(decl, dict):
        raise ValueError("spec_archive 须为对象")
    result_doc = str(decl.get("result_doc", "") or "").strip()
    merged = decl.get("merged_docs")
    if isinstance(merged, str):
        merged = [merged]
    if merged is None:
        merged = []
    if not isinstance(merged, list) or any(not isinstance(x, (str, int, float)) for x in merged):
        raise ValueError("merged_docs 须为字符串数组")
    merged_docs = [str(x).strip() for x in merged if str(x).strip()]
    reason = str(decl.get("reason", "") or "").strip()
    applicable = decl.get("applicable")
    if isinstance(applicable, bool) and not applicable:
        if not reason:
            raise ValueError("不适用声明须带非空 reason（留痕）")
        return {
            "applicable": False,
            "reason": reason,
            "result_doc": "",
            "merged_docs": [],
            "pending_verification": False,
            "recorded_at": system_local_now().isoformat(),
        }
    if result_doc and merged_docs:
        return {
            "applicable": True,
            "reason": reason,
            "result_doc": result_doc,
            "merged_docs": merged_docs,
            "pending_verification": False,
            "recorded_at": system_local_now().isoformat(),
        }
    raise ValueError("归档清单须同时含非空 result_doc 与 merged_docs（或改用 applicable=false + reason 不适用声明）")


def _verify_spec_archive_references(record: dict, host: Any) -> tuple[bool, str, bool]:
    """机械核验引用真实性: 文件路径存在 / evidence:// 过 verifier（不判内容语义）.

    返回 (ok, detail, pending)。pending=True 表示校验器不可用/故障——按提案 §4.3
    fail-open: 记 pending 标记放行（可见性轴 ≠ 终局真实性轴；与终局证据门
    fail-closed 的差异是提案 §4.3 的明确决策）。
    """
    refs = [record["result_doc"], *record["merged_docs"]]
    verifier = getattr(getattr(host, "ctx", None), "task_evidence_verifier", None)
    pending = False
    missing: list[str] = []
    for ref in refs:
        if ref.startswith("evidence://"):
            if verifier is None:
                pending = True  # fail-open（§4.3）: 校验器未装配 → pending 标记
                continue
            try:
                report = verifier.verify([ref])
            except Exception:  # noqa: BLE001 — §4.3 校验器故障 → pending
                pending = True
                continue
            if getattr(report, "status", "") != "verified":
                missing.append(f"{ref}（verifier status={getattr(report, 'status', '')}）")
        else:
            try:
                if not Path(ref).exists():
                    missing.append(ref)
            except OSError:  # noqa: PERF203 — §4.3 探针故障 → pending
                pending = True
    return (not missing), ("; ".join(missing) if missing else ""), pending


def _expected_version(args: dict) -> tuple[int | None, str | None]:
    """解析 expected_version（DESIGN-20261101 §4.6）；缺省=None 表示「尽力写」。"""
    raw = args.get("expected_version")
    if raw is None or raw == "":
        return None, None
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return None, "[参数错误] expected_version 必须是整数（取自 get_goal 的 版本: 行）"


def _version_conflict_text(exc: Any) -> str:
    """CAS 冲突回执：version_conflict + current_version + 对方 session + 最近 checkpoint 摘要."""
    last = getattr(exc, "last_checkpoint", {}) or {}
    return (
        f"[版本冲突] reason_code=version_conflict expected={getattr(exc, 'expected', '?')} "
        f"current_version={getattr(exc, 'current', '?')}；"
        f"owner={getattr(exc, 'owner_session_id', '') or '未认领'}；"
        f"对方最近 checkpoint: {str(last.get('ts') or '')} {str(last.get('what') or '')[:80]}\n"
        "该写入未被接受（goal 记录未改）；请 get_goal 取最新版本与事实后重试。"
    )


def _write_permission_gate(
    goal: dict | None, gid: str, args: dict | None = None
) -> tuple[str | None, str]:
    """DESIGN-20261101 §4.3: 跨会话写侧归属判定（存在性/state 由调用方既有分支负责）.

    返回 (拒绝文案|None, 放行标注|"")。allow_annotated 时第二项非空，须写进回执。
    """
    if goal is None:
        return None, ""
    if GoalStore.is_dispatch_plan(goal):
        return "[拒绝] 总体计划由已确认任务图的真实验收证据自动收口，不是会话 Goal。", ""
    from llm_loop.introspection.goal_coordination import (
        resolve_write_permission,
        write_refusal_text,
    )

    perm = resolve_write_permission(goal, args=args)
    if perm["decision"] == "deny":
        return write_refusal_text(gid, perm), ""
    return None, str(perm.get("note") or "")


def run_coordination_status(ctx: Any, host: Any, args: dict) -> ToolResult:
    """只读协调快照；零状态变更（DESIGN-20261101 §4.4）。"""
    audit = getattr(host, "audit_dir", None)
    if not audit:
        return ToolResult(
            ToolResultStatus.FAILURE, "[存储不可用] audit_dir 未装配", "", "coordination_status"
        )
    try:
        # 默认 0（不限窗口）：24h 默认会把"在飞但今天没动"的 goal 全隐掉——协调视图
        # 的存在理由是判断"谁在推进什么"，返回空会让调用方以为没人推进（2026-11-03 D6）。
        window = int(args.get("window_hours", 0) or 0)
    except (TypeError, ValueError):
        return ToolResult(
            ToolResultStatus.FAILURE,
            "[参数错误] window_hours 必须是整数",
            "",
            "coordination_status",
        )
    from llm_loop.introspection.goal_coordination import (
        coordination_snapshot,
        render_coordination,
    )

    try:
        snapshot = coordination_snapshot(
            str(audit),
            window_hours=max(0, window),
            only_in_flight=bool(args.get("only_in_flight", True)),
            # N1: running 段事实源由装配点注入 CorrectionContext；本层只透传。
            # 派发口传 host.ctx，直调口传 ctx；两路都给，缺装配时该段显式 degraded。
            ctx=ctx if ctx is not None else getattr(host, "ctx", None),
        )
    except Exception as exc:  # noqa: BLE001 — 采集失败如实失败，不拿空视图冒充「无活动」
        return ToolResult(
            ToolResultStatus.FAILURE, f"[协调视图不可用] {exc}", "", "coordination_status"
        )
    return ToolResult(
        ToolResultStatus.SUCCESS, render_coordination(snapshot), "", "coordination_status"
    )


def run_create_goal(ctx: Any, host: Any, args: dict) -> ToolResult:
    objective = str(args.get("objective", "")).strip()
    if not objective:
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] 缺少必填参数 'objective'（任务目标）", "", "create_goal")
    store = _store(ctx, str(host.audit_dir) if host.audit_dir else None)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[goal 存储不可用] audit_dir 未装配", "", "create_goal")
    from llm_loop.introspection.tools_status import bound_session_id

    sid = bound_session_id()
    if not sid:
        return ToolResult(
            ToolResultStatus.FAILURE,
            "[会话归属不可用] 当前执行没有可证明的 session binding；未创建 Goal。",
            "",
            "create_goal",
        )
    explicit_sid = str(args.get("session_id", "") or "").strip()
    if explicit_sid and explicit_sid != sid:
        return ToolResult(
            ToolResultStatus.FAILURE,
            "[会话归属拒绝] session_id 与运行时可信绑定不一致；未创建 Goal。",
            "",
            "create_goal",
        )
    g = store.create(
        objective,
        session_id=sid,
        spec_change_ref=str(args.get("spec_change_ref", "") or "").strip(),
    )
    # DESIGN-20261101 §5 A7: 新 goal 创建时列出其他 active goal，避免同工作重复开线
    _others: list[str] = []
    try:
        from llm_loop.introspection.goal_coordination import ownership_fields

        for item in store.list(limit=20):
            oid = str(item.get("id") or "")
            if not oid or oid == g.id or str(item.get("status")) != "active":
                continue
            _of = ownership_fields(item)
            _who = {"self": "本会话", "other": "其他会话"}.get(_of["owned_by"], _of["owned_by"])
            _others.append(f"{oid} [{_who}] {str(item.get('objective') or '')[:40]}")
    except Exception:  # noqa: BLE001 — 摘要属附加信息，失败不得阻断 create_goal
        _others = []
    _others_note = (
        "\n并行 goal（避免重复推进，用 coordination_status 看全图）:\n  " + "\n  ".join(_others[:5])
        if _others
        else ""
    )
    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[目标已创建] id={g.id} status=active\n目标: {g.objective[:200]}\n有界推进: 里程碑 checkpoint 收敛，禁止无界循环；遇边界暂停等人工确认。{_others_note}",
        "", "create_goal",
    )


def run_checkpoint_goal(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(ctx, str(host.audit_dir) if host.audit_dir else None)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[goal 存储不可用] audit_dir 未装配", "", "checkpoint_goal")
    gid = str(args.get("goal_id", "")).strip()
    what = str(args.get("what", "")).strip()
    if not gid or not what:
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] 缺少必填参数 goal_id / what", "", "checkpoint_goal")
    # DESIGN-20261101 §2.1: 跨会话写侧 pre-check（owner/session 段）
    try:
        _owned = store.get(gid)
    except GoalStoreCorruptionError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[goal 存储损坏] {exc}",
            "",
            "checkpoint_goal",
        )
    _deny, _owner_note = _write_permission_gate(_owned, gid, args)
    if _deny:
        return ToolResult(ToolResultStatus.FAILURE, _deny, "", "checkpoint_goal")
    _expected, _verr = _expected_version(args)
    if _verr:
        return ToolResult(ToolResultStatus.FAILURE, _verr, "", "checkpoint_goal")
    scope = args.get("requirements_scope")
    if scope is not None:
        try:
            import hashlib

            from llm_loop.introspection.goal_coverage import (
                parse_requirements,
                resolve_design_path,
            )

            if _expected is None or not isinstance(scope, dict):
                raise ValueError("REQ scope binding requires owner CAS and a scope object")
            if set(scope) != {"design_path", "design_sha256"}:
                raise ValueError("REQ scope must contain only design_path and design_sha256")
            path = resolve_design_path(str(host.audit_dir), str(scope["design_path"]))
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != scope["design_sha256"]:
                raise ValueError("REQ scope design SHA256 mismatch")
            design = data.decode("utf-8")
            if design.count(f"<!-- LFL-REQ-GOAL: {gid} -->") != 1:
                raise ValueError("REQ scope design Goal binding missing or mismatched")
            parse_requirements(design)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            return ToolResult(
                ToolResultStatus.FAILURE,
                f"[REQ范围绑定拒绝] {exc}; Goal未修改",
                "",
                "checkpoint_goal",
            )
    _refs_raw = args.get("evidence_refs")
    _refs: list[str] | None = None
    if _refs_raw is not None:
        if not isinstance(_refs_raw, list) or any(not isinstance(r, str) for r in _refs_raw):
            return ToolResult(
                ToolResultStatus.FAILURE,
                "[参数错误] evidence_refs 须为 evidence:// 字符串数组",
                "",
                "checkpoint_goal",
            )
        _refs = [r.strip() for r in _refs_raw if r.strip()]
    try:
        updated = store.checkpoint(
            gid,
            what=what,
            evidence=str(args.get("evidence", "")).strip(),
            path=str(args.get("path", "")).strip(),
            next_step=str(args.get("next", "")).strip(),
            expected_version=_expected,
            requirements_scope=scope,
            evidence_refs=_refs,
            decision=args.get("decision"),
        )
    except GoalVersionConflictError as exc:
        return ToolResult(ToolResultStatus.FAILURE, _version_conflict_text(exc), "", "checkpoint_goal")
    except GoalStoreCorruptionError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[goal 存储损坏] {exc}",
            "",
            "checkpoint_goal",
        )
    except ValueError as exc:
        return ToolResult(ToolResultStatus.FAILURE, f"[参数错误] {exc}", "", "checkpoint_goal")
    if updated is None:
        return ToolResult(ToolResultStatus.FAILURE, f"[checkpoint 失败] 目标 {gid} 不存在或非 active", "", "checkpoint_goal")
    n = len(updated.get("checkpoints", []))
    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[checkpoint 已记录] goal={gid} 累计 {n} 次 | 最新: {what[:100]}"
        + (f"\n注意: {_owner_note}" if _owner_note else ""),
        "", "checkpoint_goal",
    )


_EVIDENCE_REF_TOKEN = re.compile(r"evidence://\S+")


def _checkpoint_evidence_refs(cp: dict) -> list[str]:
    """检查点里可回读的证据引用（显式 evidence_refs + 证据文本里的 evidence:// 引用）."""
    refs: list[str] = []
    raw = cp.get("evidence_refs")
    if isinstance(raw, list):
        refs.extend(str(r) for r in raw if isinstance(r, str) and re.match(r"^evidence://\S+$", r))
    refs.extend(m.group(0) for m in _EVIDENCE_REF_TOKEN.finditer(str(cp.get("evidence") or "")))
    out: list[str] = []
    for ref in refs:
        if ref not in out:
            out.append(ref)
    return out[:5]


def run_get_goal(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(ctx, str(host.audit_dir) if host.audit_dir else None)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[goal 存储不可用] audit_dir 未装配", "", "get_goal")
    gid = str(args.get("goal_id", "") or "").strip()
    try:
        if gid:
            g = store.get(gid)
        else:
            from llm_loop.introspection.tools_status import bound_session_id

            sid = bound_session_id()
            g = store.get(prefer_session_id=sid, strict_session=True) if sid else None
    except GoalStoreCorruptionError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[goal 存储损坏] {exc}\n请先检查/修复 goals.jsonl，再恢复任务；程序不会猜测旧 Goal。",
            "",
            "get_goal",
        )
    if g is None:
        if gid:
            return ToolResult(ToolResultStatus.FAILURE, f"[目标不存在] {gid}", "", "get_goal")
        return ToolResult(ToolResultStatus.SUCCESS, "[无活动目标] 尚未 create_goal", "", "get_goal")
    cps = g.get("checkpoints", [])
    recent = cps[-3:][::-1]
    lines = [f"目标: {g.get('objective','')[:200]}", f"状态: {g.get('status')} | id={g.get('id')}"]
    # DESIGN-20261101 §2.2: 读侧归属标注（只追加新行，不改既有字段与顺序）
    _owned_by = ""
    try:
        from llm_loop.introspection.goal_coordination import ownership_fields, read_side_banner

        _owned_by = str(ownership_fields(g).get("owned_by") or "")
        _owner_banner = read_side_banner(g)
        if _owner_banner:
            lines.append(_owner_banner)
    except Exception:  # noqa: BLE001 — 归属标注属附加信息，派生失败不得让 get_goal 失败
        pass
    # DESIGN-20261101 §2.4: 版本号（追加行，既有行不变）
    lines.append(f"版本: {GoalStore.version_of(g)}")
    # DESIGN-20261220-goal-blocked-archive-v1: 归档出口可读（结束跟踪，不代表交付成功）
    if str(g.get("status") or "") == "archived":
        lines.append(
            f"归档: {str(g.get('archived_at') or '')} | 依据: {str(g.get('archive_reason') or '')[:200]}"
        )
    if cps:
        lines.append(f"checkpoints: {len(cps)} 次（历史记录，不构成新授权）")
        for cp in recent:
            lines.append(f"  [{cp.get('ts','')[11:19]}] {str(cp.get('what',''))[:80]}")
            _next = str(cp.get("next") or "").strip()
            if _next:
                lines.append(f"    下一步: {_next[:160]}")
            _path = str(cp.get("path") or "").strip()
            if _path:
                lines.append(f"    路径: {_path[:120]}")
            _ev = str(cp.get("evidence") or "").strip()
            if _ev:
                lines.append(f"    证据说明: {_ev[:120]}")
            # 可回读的证据引用只在原有读取授权内展示（本会话 owner）；跨会话只读不展示引用。
            _refs = _checkpoint_evidence_refs(cp) if _owned_by == "self" else []
            if _refs:
                lines.append("    证据引用（可回读）: " + ", ".join(_refs))
    else:
        lines.append("checkpoints: 无（首个里程碑后 checkpoint_goal）")
    # EVO-20261002-daa84575: spec 吸收账目跨会话可见（检索侧恢复入口）
    _spec_ref = str(g.get("spec_change_ref", "") or "").strip()
    if _spec_ref:
        _sa = g.get("spec_archive")
        if isinstance(_sa, dict):
            lines.append(
                f"spec_change_ref: {_spec_ref}（spec_archive 已记录: applicable={_sa.get('applicable')}"
                + ("，pending_verification" if _sa.get("pending_verification") else "")
                + "）"
            )
        else:
            lines.append(f"spec_change_ref: {_spec_ref}（complete 时需 spec_archive 声明，否则 BLOCKED spec_archive_missing）")
    # DESIGN-20260828: 任务图摘要（跨会话恢复一并可见，fail-open）
    if host.audit_dir:
        try:
            from llm_loop.introspection.task_store import TaskStore

            _ts = TaskStore(str(host.audit_dir)).summary_line(str(g.get("id", "")))
            if _ts:
                lines.append(_ts)
        except Exception:  # noqa: BLE001
            # 任务图摘要属附加信息（DESIGN-20260828 明示 fail-open）：读取失败不得让 get_goal 整体失败
            pass
    if str(g.get("status") or "") == "active":
        lines.append(
            "按需读取: 任务细节用 task_frontier / task_get；压缩后原文用 task_state 的引用与分页"
            "（已具备足够事实时不重复查）。"
        )
    return ToolResult(ToolResultStatus.SUCCESS, "\n".join(lines), "", "get_goal")


def _completion_commit_failure(gid: str, commit: Any) -> ToolResult | None:
    """完成短写入路径失败的如实回执；成功（completed/already_complete）返回 None."""
    if commit.outcome in ("completed", "already_complete"):
        return None
    if commit.outcome == "version_conflict":
        exc = GoalVersionConflictError(
            goal_id=gid,
            expected=int(commit.expected if commit.expected is not None else -1),
            current=int(commit.current if commit.current is not None else -1),
            owner_session_id=commit.owner_session_id,
            last_checkpoint=commit.last_checkpoint,
        )
        return ToolResult(ToolResultStatus.FAILURE, _version_conflict_text(exc), "", "update_goal")
    messages = {
        "task_ledger_changed": (
            "[收口拒绝] reason_code=task_ledger_changed\n"
            f"goal {gid} 任务图在验收后发生变化（{commit.detail[:160]}）；本次未写入。\n"
            "出口: task_frontier 重新读取最新任务图后重试。"
        ),
        "goal_changed": (
            "[收口拒绝] reason_code=goal_changed\n"
            f"goal {gid} 在验收后发生变化（{commit.detail[:160]}）；本次未写入。\n"
            "出口: get_goal 重新读取最新目标事实后重试。"
        ),
        "goal_inactive": f"[状态更新拒绝] {commit.detail[:200] or 'goal 非 active'}",
        "lock_unavailable": (
            "[收口拒绝] reason_code=lock_unavailable\n"
            "任务写锁不可用，完成状态未写入（fail-closed）；请稍后重试或检查审计目录写权限。"
        ),
        "error": f"[收口失败] goal {gid} 完成状态写入失败（{commit.detail[:200]}）；未宣称完成。",
    }
    return ToolResult(
        ToolResultStatus.FAILURE,
        messages.get(commit.outcome, f"[收口失败] {commit.outcome}: {commit.detail[:200]}"),
        "",
        "update_goal",
    )


def run_update_goal(ctx: Any, host: Any, args: dict) -> ToolResult:
    store = _store(ctx, str(host.audit_dir) if host.audit_dir else None)
    if store is None:
        return ToolResult(ToolResultStatus.FAILURE, "[goal 存储不可用] audit_dir 未装配", "", "update_goal")
    gid = str(args.get("goal_id", "")).strip()
    status = str(args.get("status", "")).strip()
    if not gid or status not in ("complete", "blocked", "archived"):
        return ToolResult(ToolResultStatus.FAILURE, "[参数错误] goal_id + status ∈ {complete, blocked, archived}", "", "update_goal")
    # EVO-20260923-6bcc4880: 证据门前置可读性探针——goal 记录损坏/不存在优先如实报告，
    # 不被证据门 BLOCKED 掩盖诊断（与 store.update 既有错误分支同文案）。
    try:
        _probe = store.get(gid)
    except GoalStoreCorruptionError as exc:
        return ToolResult(
            ToolResultStatus.FAILURE,
            f"[goal 存储损坏] {exc}",
            "",
            "update_goal",
        )
    if _probe is None:
        return ToolResult(ToolResultStatus.FAILURE, f"[更新失败] 目标 {gid} 不存在", "", "update_goal")
    # DESIGN-20261101 §2.1: 跨会话写侧 pre-check（存在性已过 → owner/session → 版本 → 状态）
    _deny, _owner_note = _write_permission_gate(_probe, gid, args)
    if _deny:
        return ToolResult(ToolResultStatus.FAILURE, _deny, "", "update_goal")
    _expected, _verr = _expected_version(args)
    if _verr:
        return ToolResult(ToolResultStatus.FAILURE, _verr, "", "update_goal")
    # DESIGN-20261220-goal-blocked-archive-v1: archived 是 blocked 的归档出口，
    # 只走 archive_gate（reason 非空 + 当前 blocked/archived）；不走 complete 证据门。
    if status == "archived":
        _archive = archive_gate(host, gid, args, _probe)
        if _archive is not None:
            return _archive
    # DESIGN-20260828 Task Frontier §2.1: complete 前置校验——任务图存在 open 任务时
    # 拒绝收口（pending/in_progress 需推进终态；blocked/failed 需取消或人工 waive）。
    # EVO-20260923-6bcc4880 §步骤2: 终局证据硬门——complete 是终局裁决书写，
    # 无程序可验证据即 BLOCKED 拒绝书写（拒绝的是书写，不是记录：ToolResult 进历史/事件流）；
    # blocked/archived 是出口，不走此门。账本不可读时 fail-closed（不写终局，非照写）。
    _completion_proof = None
    if status == "complete":
        _gate, _completion_proof = complete_gate_with_proof(host, gid, args)
        if _gate is not None:
            return _gate
    # EVO-20261002-daa84575 §3: spec 吸收归档门（G5，可见性轴）。
    # 终局证据门保证"终局为真"；本门只保证"spec 吸收账目跨会话可见"。机械边界:
    # 只查声明存在 + 引用真实，不判回写内容语义（语义质量归 tasks 验收 + 人审）。
    # 未声明 spec_change_ref 的旧 Goal: 零行为变化红线——仅一次性提示，不阻断。
    _spec_archive_record: dict | None = None
    _spec_note = ""
    if status == "complete":
        _spec_ref = str(_probe.get("spec_change_ref", "") or "").strip()
        _decl = args.get("spec_archive")
        if _decl is None:
            if _spec_ref:
                return ToolResult(
                    ToolResultStatus.BLOCKED,
                    "[spec 归档门] reason_code=spec_archive_missing\n"
                    f"goal {gid} 声明了 spec_change_ref={_spec_ref}，complete 须带 spec_archive 声明:\n"
                    "① 归档清单 {result_doc: <结果清单路径或 evidence://>, merged_docs: [<吸收后 docs/ 路径>]}"
                    "（引用须真实存在，机械核验）;\n"
                    "② 显式不适用 {applicable: false, reason: <纯分析类 Goal 等>}。\n"
                    "出口: 补归档清单重试 / 声明不适用重试 / 请人工确认 waive。",
                    "",
                    "update_goal",
                )
            _spec_note = (
                "\n提示: 本 Goal 未声明 spec_change_ref；若任务产生了 spec 变更吸收，"
                "可带 spec_archive 声明（归档清单或 applicable=false）补充留痕（EVO-20261002-daa84575）。"
            )
        else:
            try:
                _rec = _parse_spec_archive_declaration(_decl)
                if _rec["applicable"]:
                    _ok, _detail, _pending = _verify_spec_archive_references(_rec, host)
                    if not _ok:
                        return ToolResult(
                            ToolResultStatus.BLOCKED,
                            "[spec 归档门] reason_code=spec_archive_missing\n"
                            f"spec_archive 引用未过真实性核验: {_detail}\n"
                            "出口: 修正引用后重试 / 声明不适用重试 / 请人工确认 waive。",
                            "",
                            "update_goal",
                        )
                    if _pending:
                        _rec["pending_verification"] = True
                _spec_archive_record = _rec
                _spec_note = (
                    f"\nspec_archive 已记录: applicable={_rec['applicable']}"
                    + ("（pending_verification: 校验器不可用，已留标记）" if _rec.get("pending_verification") else "")
                )
            except ValueError as exc:
                return ToolResult(
                    ToolResultStatus.BLOCKED,
                    f"[spec 归档门] reason_code=spec_archive_missing\n声明形态无效: {exc}\n"
                    "出口: 修正 spec_archive 声明后重试，或请人工确认 waive。",
                    "",
                    "update_goal",
                )
            except Exception as exc:  # noqa: BLE001 — §4.3 fail-open: 校验器故障记 pending 放行
                _spec_archive_record = {
                    "applicable": True,
                    "reason": "",
                    "result_doc": str(_decl.get("result_doc", "")) if isinstance(_decl, dict) else "",
                    "merged_docs": [],
                    "pending_verification": True,
                    "recorded_at": system_local_now().isoformat(),
                    "note": f"checker_failure: {exc}",
                }
                _spec_note = "\nspec_archive 已记录（pending_verification: 校验器故障 fail-open）"
    if status == "complete" and _completion_proof is not None:
        _commit = commit_goal_completion(
            host,
            gid,
            proof=_completion_proof,
            expected_version=_expected,
            reason=str(args.get("reason", "")).strip(),
            spec_archive=_spec_archive_record,
        )
        _failed = _completion_commit_failure(gid, _commit)
        if _failed is not None:
            return _failed
        g = _commit.goal
    else:
        try:
            g = store.update(
                gid,
                status,
                reason=str(args.get("reason", "")).strip(),
                spec_archive=_spec_archive_record,
                expected_version=_expected,
            )
        except GoalVersionConflictError as exc:
            return ToolResult(ToolResultStatus.FAILURE, _version_conflict_text(exc), "", "update_goal")
        except GoalStoreCorruptionError as exc:
            return ToolResult(
                ToolResultStatus.FAILURE,
                f"[goal 存储损坏] {exc}",
                "",
                "update_goal",
            )
        except ValueError as exc:
            return ToolResult(ToolResultStatus.FAILURE, f"[状态更新拒绝] {exc}", "", "update_goal")
    if g is None:
        return ToolResult(ToolResultStatus.FAILURE, f"[更新失败] 目标 {gid} 不存在", "", "update_goal")
    return ToolResult(
        ToolResultStatus.SUCCESS,
        f"[目标已更新] {gid} → {status}" + (f"\n理由: {str(args.get('reason',''))[:150]}" if args.get("reason") else "") + _spec_note
        + (f"\n注意: {_owner_note}" if _owner_note else ""),
        "", "update_goal",
    )
