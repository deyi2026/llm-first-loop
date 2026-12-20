// Human Turn 队列 dock（feature/webui-human-turn-queue-20260910；
// 20260922 对齐 DSH QueueDock 交互）：
// 生成中 Cmd/Ctrl+Enter 排队消息在 composer 上方 dock 展示；行操作三件套：
// 编辑（撤回并回填草稿）/ 删除（纯移除）/ 立即插入（live-run 真插话，仅运行中可用）；
// 已被领取（claimed）或插话流转中的行按钮禁用并显示状态。
// 活跃项存在时 3s 轮询收敛（多标签互操作：另一标签领取/取消也可见）。
// Owner 2026-12-12 03:08 P0：系统来源（origin 非空）与人类消息分流——系统通知
// 单独简要聚合（来源+请求号+状态，不展示长 JSON），不提供插入按钮；普通消息
// 三件套保持真实可用。claimed 显示「已领取执行中」而非「发送中」。

import { useEffect, useRef, useState } from "react";
import {
  interjectQueueTurn,
  reapplyContinuationTurn,
  settleContinuationTurn,
  settleNotificationTurn,
  refreshQueue,
  removeQueueTurn,
  useConversation,
  withdrawQueueTurn,
} from "../../core/conversation";
import {
  CONTINUATION_RECHECK_ENDPOINT,
  CONTINUATION_SETTLE_ENDPOINT,
  actualModelOfOverloadRow,
} from "../../core/chat";
import type { ContinuationJumpTarget, ContinuationRow, OverloadHandoffRow } from "../../core/chat";
import { goalFocusStore } from "../../core/goalFocus";
import { mainViewStore, useCurrentSessionId } from "../../core/stores";
import { queueZh as zh } from "../../i18n/zh";

/** 过载让出交接项的来源标记（B: human_turn_queue.py:58 OVERLOAD_HANDOFF_ORIGIN）。 */
const OVERLOAD_HANDOFF_ORIGIN = "overload_handoff";
/** 可被显式取消的交接/接续状态（B: human_turn_queue.py:899-919 cancel_with_item）。 */
const HANDOFF_CANCELLABLE_STATES = new Set(["handoff_pending", "queued"]);
/**
 * 任务预算撤销/停止相位（B: yield_continuation.py:151-153 _REVOKED_BUDGET_PHASES）。
 * 只用于展示「已撤销/停止」事实，不构成任何放行判断。
 */
const REVOKED_BUDGET_PHASES = new Set([
  "stopped",
  "closed",
  "closed_verified",
  "cancelled",
  "canceled",
  "revoked",
  "settling",
]);

function fmtEpochSeconds(ts: number): string {
  return ts > 0 ? new Date(ts * 1000).toLocaleString() : "";
}

function textOf(value: unknown, fallback = "未提供"): string {
  return typeof value === "string" && value ? value : fallback;
}

/** 实际模型只来自权威事实（替补回执 to → run 终态 model_used）；都没有就如实写未提供。 */
function actualModelOf(row: OverloadHandoffRow): string {
  const actual = actualModelOfOverloadRow(row);
  return actual ? `${actual.model}（来源 ${actual.source}）` : "未提供（无替补回执/run 终态模型事实）";
}

/** 替补回执原样展示（from → to + reason）；没有回执即空串。 */
function fallbackLineOf(row: OverloadHandoffRow): string {
  const receipt = row.fallback_receipt;
  if (!receipt) return "";
  const from = textOf(receipt.from, "");
  const to = textOf(receipt.to, "");
  const reason = textOf(receipt.reason, "");
  if (!from && !to && !reason) return "";
  return ` · 替补回执 ${from || "未提供"} → ${to || "未提供"}${reason ? `（${reason}）` : ""}`;
}

function runEndReasonOf(row: OverloadHandoffRow): string {
  const reason = row.result_state.run_end.reason ?? row.run_end.reason;
  return typeof reason === "string" && reason ? reason : "";
}

/** 接续行任务预算：只读展示 D7 §4 数值事实与撤销/停止相位，缺失即如实标注。 */
function continuationBudgetLine(row: ContinuationRow): string {
  const budget = row.task_budget;
  const phase = textOf(budget.phase);
  const stopReason = textOf(budget.stop_reason, "");
  const revoked =
    REVOKED_BUDGET_PHASES.has(String(budget.phase || "").toLowerCase()) || Boolean(stopReason);
  const numeric = textOf(budget.numeric_status);
  const remaining =
    budget.remaining === undefined || budget.remaining === null ? "未提供" : String(budget.remaining);
  const outstanding =
    budget.outstanding_or_unknown === undefined || budget.outstanding_or_unknown === null
      ? "未提供"
      : String(budget.outstanding_or_unknown);
  const overLimit = Array.isArray(budget.over_limit_dimensions)
    ? budget.over_limit_dimensions.map((x) => String(x)).join(",") || "无"
    : "未提供";
  return [
    `任务预算 ${row.task_budget_status}`,
    `数值 ${numeric}`,
    `剩余 ${remaining}`,
    `未结/未知 ${outstanding}`,
    `超限维度 ${overLimit}`,
    `相位 ${phase}`,
    revoked ? `已撤销/停止${stopReason ? `（${stopReason}）` : ""}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

const UNKNOWN_LITERAL = "unknown";

/** 后端字面量 unknown（权威未知）与「键缺失=旧响应」必须区分，不得互相冒充。 */
function isUnknownLiteral(value: unknown): boolean {
  return value === UNKNOWN_LITERAL;
}

function factText(value: unknown, fallback = "未提供"): string {
  if (typeof value === "string") return value ? value : fallback;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.length ? `${value.length} 项` : "无";
  if (value === null || value === undefined) return fallback;
  return String(value);
}

/** 键缺失（null/undefined）= 旧响应未投影；与后端字面量 unknown（权威未知）严格区分。 */
function isAbsent(value: unknown): boolean {
  return value === null || value === undefined;
}

/** V12-B6 接续行模型事实：请求模型与实际模型分列；绝不以 requested_model 冒充 actual_model。 */
function continuationModelLine(row: ContinuationRow): string {
  if (isAbsent(row.model_policy_status) && isAbsent(row.actual_model)) {
    return "请求模型 / 实际模型：后端未提供模型事实（旧响应，无 model_policy/actual_model 字段）；不以请求模型冒充实际模型。";
  }
  const requested = isAbsent(row.requested_model)
    ? "未提供（后端未投影请求模型）"
    : isUnknownLiteral(row.requested_model) || !row.requested_model
      ? "未提供（unknown）"
      : row.requested_model;
  const source = isAbsent(row.actual_model_source)
    ? "未提供"
    : isUnknownLiteral(row.actual_model_source) || !row.actual_model_source
      ? "未提供（unknown）"
      : row.actual_model_source;
  const actual = isAbsent(row.actual_model)
    ? "未提供（后端未投影实际模型事实）"
    : isUnknownLiteral(row.actual_model) || !row.actual_model
      ? "未提供（后端标注 unknown，无权威实际模型事实）"
      : `${row.actual_model}（来源 ${source}）`;
  return [
    `请求模型：${requested}`,
    `实际模型：${actual}`,
    `模型策略状态：${row.model_policy_status ?? "未提供"}`,
    `会话覆盖：${factText(row.session_model_override)}`,
    `严格覆盖：${factText(row.override_strict)}`,
  ].join(" · ");
}

/** V12-B6 原任务（被接续的那一轮）。 */
function continuationOriginalTaskLine(row: ContinuationRow): string {
  const t = row.original_task;
  if (!t) return "原任务：后端未提供 original_task（旧响应）；仅展示 goal/task 标识。";
  const evidence = t.progress_evidence;
  const evidenceKeys =
    evidence && typeof evidence === "object" && !Array.isArray(evidence)
      ? Object.keys(evidence as Record<string, unknown>).length
      : 0;
  return [
    `原任务：${factText(t.goal_id)} / ${factText(t.task_id)}`,
    `原代次 ${factText(t.origin_run_generation)}`,
    `已完成轮次 ${factText(t.rounds_completed)}`,
    `交接原因码 ${factText(t.reason_codes, "无")}`,
    `进度证据字段 ${evidenceKeys} 项`,
    `交接建立 ${factText(t.handoff_created_at)}`,
  ].join(" · ");
}

/** V12-B6 回执（已结算/未结算/被拦声明/截断与过载事实/接续后复核）。 */
function continuationReceiptsLine(row: ContinuationRow): string {
  const r = row.receipts;
  if (!r) return "回执：后端未提供 receipts（旧响应）。";
  const block = (value: unknown): Record<string, unknown> =>
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {};
  const truncation = block(r.truncation);
  const overload = block(r.overload);
  return [
    `回执：结算状态 ${factText(r.settlement_status)}`,
    `已结算引用 ${Array.isArray(r.settled_refs) ? r.settled_refs.length : "未提供"}`,
    `未结算 ${Array.isArray(r.unsettled) ? r.unsettled.length : "未提供"}`,
    `待收口 ${Array.isArray(r.pending_receipt_recovery) ? r.pending_receipt_recovery.length : "未提供"}`,
    `被拦工具声明 ${factText(r.blocked_tool_declarations)}`,
    `被拦回执已落盘 ${factText(r.blocked_receipts_durable)}`,
    `截断余量 ${factText(r.truncated_remainder)}`,
    `截断 scope ${factText(truncation.scope)}`,
    `截断事实序号 ${factText(truncation.fact_seq)}`,
    `过载事实序号 ${factText(overload.fact_seq)}`,
    `接续后被拦回执数 ${factText(r.attached_blocked_receipt_count)}`,
    `接续后新鲜回读 ${factText(r.attached_fresh_readback)}`,
  ].join(" · ");
}

/** V12-B6 预算有效值/来源/迁移/UNKNOWN（只读；不提供任何调整/保存入口）。 */
function continuationBudgetDetailLine(row: ContinuationRow): string {
  const b = row.budget;
  if (!b) return "预算有效值/来源/迁移：后端未提供 budget（旧响应）。";
  const output =
    b.output_budget === "not_provided_by_handoff_facts"
      ? "未提供（交接事实未携带）"
      : factText(b.output_budget);
  return [
    `预算：轮次状态 ${factText(b.round_status)}`,
    `轮次上限 ${factText(b.round_max_iterations)}`,
    `轮次来源 ${factText(b.round_source)}`,
    `运行时覆盖 ${factText(b.round_runtime_override)}`,
    `无固定轮次上限 ${factText(b.no_fixed_round_limit)}`,
    `接续有效轮次预算 ${factText(b.effective_round_budget)}`,
    `预算决议 ${factText(b.budget_resolution)}`,
    `允许刷新预算 ${factText(b.budget_reset_allowed)}`,
    `仅接续未完成 ${factText(b.resumes_unfinished_only)}`,
    `任务预算 ${factText(b.task_status)}`,
    `任务预算 ID ${factText(b.task_budget_id)}`,
    `任务相位 ${factText(b.task_phase)}`,
    `任务停止原因 ${factText(b.task_stop_reason)}`,
    `单次输出预算 ${output}`,
  ].join(" · ");
}

/** V12-B6 恢复终态与凭据（签发/撤销/消费）。 */
function continuationRecoveryLine(row: ContinuationRow): string {
  const r = row.recovery;
  if (!r) return "恢复终态/动作：后端未提供 recovery（旧响应）；仅按状态判定可取消性。";
  const attached = r.attached === true ? "是" : r.attached === false ? "否" : "未核验（unknown）";
  const seq = isUnknownLiteral(r.attached_continuation_seq)
    ? "unknown"
    : String(r.attached_continuation_seq);
  return [
    `恢复终态 ${r.state || "未提供"}`,
    r.final_hold ? "终态 HOLD" : "非终态 HOLD",
    `已接续 ${attached}`,
    `接续事实序号 ${seq}`,
    `凭据 ${r.claim.issued ? `已签发${r.claim.claim_id ? `（${r.claim.claim_id}）` : ""}` : "未签发"}`,
    r.claim.revoked ? "凭据已撤销" : "",
    r.claim.consumed ? "凭据已消费" : "",
    `已重新申请 ${r.reapply_request_count} 次`,
    r.run_error ? `run 错误 ${r.run_error}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

function jumpTargetText(label: string, t: ContinuationJumpTarget): string {
  const avail =
    t.available === true ? "可用" : t.available === false ? "不可用" : "未核验（unknown）";
  return [
    `${label}：${avail}`,
    t.target ? `目标 ${t.target}` : "目标未提供",
    t.reason ? `原因 ${t.reason}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * V12-D2-04（UI-01）目标详情入口：任务中心既有鉴权端点 GET /api/v1/task-center/goals/{goal_id}
 * （web/task_center_routes.py:55；未知目标 404 goal_not_found）。后端按原样插值 goal_id，
 * 前端只接受无需转义的 id，避免两端构造不一致。
 */
const GOAL_DETAIL_PATH = "/api/v1/task-center/goals/";
const PLAIN_GOAL_ID = /^[A-Za-z0-9._:-]+$/;

/**
 * 目标跳转闸：只有后端显式 available=true、行内 goal_id 可用、且后端 target 与已核验入口
 * 逐字一致时才渲染按钮；点击只发起「任务中心按 id 读取详情」，目标是否存在由后端回答。
 */
function goalJumpGate(row: ContinuationRow): { ok: boolean; goalId: string; reason: string } {
  const j = row.jump_targets;
  if (!j) return { ok: false, goalId: "", reason: "后端未提供 jump_targets（旧响应）" };
  if (j.goal.available !== true) {
    return {
      ok: false,
      goalId: "",
      reason:
        j.goal.available === false
          ? `后端判定不可用${j.goal.reason ? `（${j.goal.reason}）` : ""}`
          : "后端未核验（unknown）",
    };
  }
  const goalId = row.goal_id;
  if (!goalId || goalId === "unknown" || !PLAIN_GOAL_ID.test(goalId)) {
    return { ok: false, goalId: "", reason: "行内 goal_id 缺失或不可用" };
  }
  if (j.goal.target !== `${GOAL_DETAIL_PATH}${goalId}`) {
    return {
      ok: false,
      goalId: "",
      reason: `后端目标 ${j.goal.target || "未提供"} 与已核验入口 ${GOAL_DETAIL_PATH}{goal_id} 不一致`,
    };
  }
  return { ok: true, goalId, reason: "经任务中心鉴权详情入口按 id 读取（目标不存在时后端返回 404）" };
}

/**
 * V12-B6 跳转目标：事实区只展示权威目标与可用性（不含任何控件）。
 * 会话目标恒为当前会话（端点按会话过滤）→ 无需跳转；目标详情跳转见 goalJumpGate。
 */
function continuationJumpLine(
  row: ContinuationRow,
  currentSessionId: string | null,
  goalJump: { ok: boolean; reason: string },
): string {
  const j = row.jump_targets;
  if (!j) return "跳转目标：后端未提供 jump_targets（旧响应）；不提供跳转入口。";
  const inCurrent = Boolean(currentSessionId) && row.session_id === currentSessionId;
  const session =
    j.session.available === true && inCurrent
      ? "会话：已在当前会话（后端已核验存在；无需跳转，不渲染按钮）"
      : jumpTargetText("会话", j.session);
  return [
    session,
    jumpTargetText("目标", j.goal),
    goalJump.ok
      ? "目标详情跳转已接线：操作区按钮经任务中心鉴权详情入口按 id 读取"
      : `目标详情跳转未提供：${goalJump.reason}（不渲染跳转按钮）`,
  ].join(" · ");
}

/** 取消闸：B6 有 recovery 时以后端 cancel_available 为准；旧响应按状态闸（queued|handoff_pending）。 */
function cancelGate(row: ContinuationRow): boolean {
  return row.recovery ? row.recovery.cancel_available : HANDOFF_CANCELLABLE_STATES.has(row.state);
}

/** 重新申请闸：只有后端显式 reapply_available=true 且入口与已核验端点一致且幂等键齐备才渲染按钮。 */
function reapplyGate(row: ContinuationRow): { ok: boolean; reason: string } {
  const r = row.recovery;
  if (!r) {
    return {
      ok: false,
      reason: "继续/重新申请：后端未提供接续入口与恢复事实（旧响应）；不渲染入口按钮。",
    };
  }
  if (!r.reapply_available) {
    return {
      ok: false,
      reason: `继续/重新申请：后端判定当前不可重新申请（状态 ${
        r.state || "未提供"
      }；仅终态 HOLD 可交回重判）；不渲染入口按钮。`,
    };
  }
  if (r.reapply_endpoint !== CONTINUATION_RECHECK_ENDPOINT) {
    return {
      ok: false,
      reason: `继续/重新申请：后端声明的接续入口 ${
        r.reapply_endpoint || "未提供"
      } 与前端已核验入口 ${CONTINUATION_RECHECK_ENDPOINT} 不一致；不发送请求。`,
    };
  }
  if (!row.handoff_id) {
    return {
      ok: false,
      reason: "继续/重新申请：缺少权威 handoff_id（幂等键），无法构造合法请求；不发送请求。",
    };
  }
  return {
    ok: true,
    reason: "交回后端 bounded tick 按同一权威事实重判（不新建接续项、不签发凭据、不结算、不启动 run）",
  };
}

/**
 * 已承接结清闸（V13-D2）：只有后端显式 settle_available=true 且入口与已核验端点一致
 * 且幂等键与 goal 绑定齐备才渲染按钮。承接代次取点击瞬间 active run（组件内再核）。
 */
function settleGate(row: ContinuationRow): { ok: boolean; reason: string } {
  const r = row.recovery;
  if (!r) {
    return {
      ok: false,
      reason: "已承接结清：后端未提供接续入口与恢复事实（旧响应）；不渲染入口按钮。",
    };
  }
  if (!r.settle_available) {
    return {
      ok: false,
      reason: `已承接结清：后端判定当前不可结清（状态 ${
        r.state || "未提供"
      }；仅终态 HOLD 且无未结算面可记为由新 run 承接）；不渲染入口按钮。`,
    };
  }
  if (r.settle_endpoint !== CONTINUATION_SETTLE_ENDPOINT) {
    return {
      ok: false,
      reason: `已承接结清：后端声明的入口 ${
        r.settle_endpoint || "未提供"
      } 与前端已核验入口 ${CONTINUATION_SETTLE_ENDPOINT} 不一致；不发送请求。`,
    };
  }
  if (!row.handoff_id) {
    return {
      ok: false,
      reason: "已承接结清：缺少权威 handoff_id（幂等键），无法构造合法请求；不发送请求。",
    };
  }
  if (!row.goal_id || row.goal_id === "unknown") {
    return {
      ok: false,
      reason: "已承接结清：接续项未绑定可核验的目标（goal_id 未知），不得凭空结清；不发送请求。",
    };
  }
  return {
    ok: true,
    reason: `把未完成语义记为由当前 run 承接（absorbed 终态；后端机械核验无未结算面/代次/目标绑定，任一不满足即拒绝零写入；审计保留）`,
  };
}

/**
 * 观测态事实是否被投影：归一化行看 `observation_facts_present`；
 * 直接注入 store 的原始行按键存在性判定（两条路径都不得把「未提供」当成「非观测态」）。
 */
function hasObservationFacts(row: OverloadHandoffRow): boolean {
  if (typeof row.observation_facts_present === "boolean") return row.observation_facts_present;
  return "observation_only" in row || "dispatchable" in row;
}

/** V12-B6 过载账本条目的观测化事实（唯一可派发项是接续项）。 */
function handoffObservationLine(row: OverloadHandoffRow): string {
  if (!hasObservationFacts(row)) {
    return "观测/派发：后端未提供观测态字段（旧响应）。";
  }
  return [
    row.observation_only ? "仅观测（永不派发）" : "非观测态",
    `可派发 ${row.dispatchable ? "是" : "否"}`,
    `绑定交接序号 ${factText(row.bound_handoff_seq)}`,
    `绑定幂等键 ${row.bound_idempotency_key ? row.bound_idempotency_key.slice(0, 12) : "未提供"}`,
    `观测于 ${fmtEpochSeconds(row.observed_at) || "未提供"}`,
    `权威接续 ${row.unified_continuation || "未提供"}`,
  ].join(" · ");
}

export function ChatQueue() {
  const conv = useConversation();
  const currentSessionId = useCurrentSessionId();
  const [expanded, setExpanded] = useState(true);
  // V13-UX（Owner 指令 2026-12-11）：接续与等待恢复三区默认折叠；展开只影响展示，
  // 不影响轮询/可见性恢复语义（后台接续不因折叠停止）。
  const [projectionsExpanded, setProjectionsExpanded] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [reapplying, setReapplying] = useState<string | null>(null);
  const [settling, setSettling] = useState<string | null>(null);
  const acting = useRef(false);
  const [inserting, setInserting] = useState<string | null>(null);
  const items = conv.queueItems;
  // Owner 2026-12-12 03:08 P0：系统来源（origin 非空）与人类消息分流展示——
  // 系统通知单独简要聚合（仅待发审批接续可申请插入），普通消息机制原样保留。
  const systemItems = items.filter((it) => Boolean(it.origin));
  const humanItems = items.filter((it) => !it.origin);
  const handoffs = conv.overloadHandoffs ?? [];
  const handoffStatus = conv.overloadHandoffsStatus ?? "unknown";
  const handoffCount = conv.overloadHandoffsCount ?? handoffs.length;
  const continuations = conv.continuations ?? [];
  const continuationStatus = conv.continuationsStatus ?? "unknown";
  const continuationCount = conv.continuationsCount ?? continuations.length;
  const observations = conv.expiredObservations ?? [];
  const observationStatus = conv.observationsStatus ?? "unknown";
  const observationCount = conv.expiredObservationsCount ?? observations.length;
  const streaming = Boolean(conv.streaming || conv.backgroundRunning);
  const canInterject = streaming && Boolean(conv.activeRunGeneration);
  const interjectTitle = canInterject
    ? zh.queueInterjectWithdrawHint
    : streaming
      ? zh.queueInterjectIdentityPending
      : zh.queueInterjectUnavailable;

  // 活跃项存在时轮询镜像（claimed→发送中、queued→待发；终态项不返回所以列表自动缩短）。
  // 交接项不新增轮询：只在既有触发点（可见性变化/显式刷新/既有轮询/写操作后）收敛。
  const hasItems = items.length > 0;
  const queueSessionId = items[0]?.session_id;
  const projectionSessionId =
    handoffs[0]?.session_id ?? continuations[0]?.session_id ?? observations[0]?.session_id;
  // V12-C57 P1 修复（独审batch4）：可见性闸与下方渲染闸对齐——unavailable/legacy/available
  // 全部非 unknown 态都需要可见性（旧后端 legacy 与 available 空态在队列空时不得整坞 return null，
  // 否则「真实空 ≠ 假空：unknown/legacy 不冒充『无交接项』」的披露契约不可达）。
  const needsProjectionVisibility =
    handoffs.length > 0 || handoffStatus !== "unknown" ||
    continuations.length > 0 || continuationStatus !== "unknown" ||
    observations.length > 0 || observationStatus !== "unknown";
  useEffect(() => {
    const sid = (queueSessionId ?? projectionSessionId) as string | undefined;
    if (!sid) return;
    const poll = () => { if (!document.hidden) void refreshQueue(sid); };
    if (!hasItems) {
      if (!needsProjectionVisibility) return;
      document.addEventListener("visibilitychange", poll);
      return () => document.removeEventListener("visibilitychange", poll);
    }
    const t = window.setInterval(poll, 3000);
    document.addEventListener("visibilitychange", poll);
    return () => {
      window.clearInterval(t);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [hasItems, queueSessionId, projectionSessionId, needsProjectionVisibility]);

  // 没有任何可展示事实时不渲染 dock（真实空 ≠ 假空：unknown/legacy 不冒充「无交接项」）。
  if (items.length === 0 && !feedback && !needsProjectionVisibility) {
    return null;
  }
  const queuedCount = items.filter((it) => it.status === "queued").length;
  const statusLabel = (status: string) => {
    if (status === "claimed") return zh.queueItemSending;
    if (status === "interject_pending") return zh.queueInterjectPending;
    if (status === "interject_received") return zh.queueInterjectReceived;
    if (status === "served") return zh.queueServed;
    return "";
  };
  // 系统通知来源的简要标签（不展示原始 JSON 正文，只给来源+请求号+状态）。
  const systemOriginLabel = (origin: string | undefined) => {
    switch (origin) {
      case "escalation_resume":
        return "审批接续";
      case "task_center_plan":
        return "任务计划";
      case "task_center_plan_followup":
        return "任务跟进";
      case "task_center_coordination":
        return "任务协同";
      case "coordinator_light":
      case "coordinator_light_resume":
        return "协调派工";
      case "barrier_window":
      case "recovery_requeue":
        return "恢复重排";
      case OVERLOAD_HANDOFF_ORIGIN:
      case "overload_direct_observation":
        return "过载接续";
      case "yield_continuation":
        return "系统接续";
      default:
        return origin || "系统";
    }
  };
  const act = async (
    fn: (queueId: string) => Promise<{ ok: boolean; detail?: string }>,
    queueId: string,
    success?: string
  ) => {
    const result = await fn(queueId);
    setFeedback(result.ok ? (success ?? "") : (result.detail ?? "操作失败，请重试"));
  };
  const insertApproval = async (queueId: string) => {
    const generation = conv.activeRunGeneration;
    if (acting.current || !streaming || !generation) return;
    acting.current = true;
    setInserting(queueId);
    try {
      await act((id) => interjectQueueTurn(id, generation), queueId, "已提交审批接续，请查看接收状态");
    } finally {
      acting.current = false;
      setInserting(null);
    }
  };
  const refreshSessionId = (queueSessionId ?? projectionSessionId) as string | undefined;
  const cancelProjection = async (queueId: string, okMessage: string) => {
    // 重复点击不产生重复副作用：一次在途只发一个 DELETE。
    if (acting.current) return;
    acting.current = true;
    setCancelling(queueId);
    try {
      const result = await removeQueueTurn(queueId);
      setFeedback(result.ok ? okMessage : (result.detail ?? "取消未确认，请刷新核对"));
    } finally {
      acting.current = false;
      setCancelling(null);
    }
  };
  const cancelHandoff = (queueId: string) => cancelProjection(queueId, "已取消交接项（人工处置）");
  const cancelContinuation = (queueId: string) =>
    cancelProjection(queueId, "已取消接续项（人工处置）");
  const reapplyContinuation = async (row: ContinuationRow) => {
    // 重复点击不产生重复副作用：一次在途只发一个 POST（幂等键 = handoff_id）。
    if (acting.current) return;
    acting.current = true;
    setReapplying(row.queue_id);
    try {
      const result = await reapplyContinuationTurn(row.queue_id, row.handoff_id);
      setFeedback(result.detail);
    } finally {
      acting.current = false;
      setReapplying(null);
    }
  };
  const settleContinuation = async (row: ContinuationRow) => {
    // 重复点击不产生重复副作用：一次在途只发一个 POST（幂等键 = handoff_id，
    // 后端 already_absorbed 幂等；承接代次/goal 绑定由后端六道机械前置再核）。
    if (acting.current) return;
    acting.current = true;
    setSettling(row.queue_id);
    try {
      const result = await settleContinuationTurn(row.queue_id, row.handoff_id, row.goal_id);
      setFeedback(result.detail);
    } finally {
      acting.current = false;
      setSettling(null);
    }
  };
  // Owner 2026-12-12 03:08 P0：系统通知「标记已生效」——后端按真实执行回执机械对账，
  // 任一前置不满足即 409 零写入并把原因透出到反馈行（不给静默失败）。
  const settleNotice = async (queueId: string) => {
    if (acting.current) return;
    acting.current = true;
    setSettling(queueId);
    try {
      const result = await settleNotificationTurn(queueId);
      setFeedback(result.detail);
    } finally {
      acting.current = false;
      setSettling(null);
    }
  };

  // V13-UX 折叠状态栏摘要契约：三源 available 且计数/数组一致且全 0 → 仅「无待恢复任务」；
  // 有项显示真实分类数量与恢复中数量（next_recovery_at>0 = 后端已排程自动恢复）；
  // 需人工处置（无自动恢复时间）/过期观察/读取失败/旧响应/计数不一致显式提示；
  // unknown（权威未知）绝不伪装成 0。分类各自计数、不做跨类加总，避免把同一权威恢复项重复计入总数。
  const handoffRecovering = handoffs.filter((r) => r.next_recovery_at > 0).length;
  const continuationRecovering = continuations.filter((r) => r.next_recovery_at > 0).length;
  const handoffManual = handoffs.length - handoffRecovering;
  const continuationManual = continuations.length - continuationRecovering;
  const projectionsAllZeroReady =
    handoffStatus === "available" &&
    handoffCount === handoffs.length &&
    continuationStatus === "available" &&
    continuationCount === continuations.length &&
    observationStatus === "available" &&
    observationCount === observations.length &&
    handoffs.length === 0 &&
    continuations.length === 0 &&
    observations.length === 0;
  const projectionSegments: string[] = [];
  if (handoffs.length > 0) {
    projectionSegments.push(
      `交接 ${handoffs.length}` +
        (handoffStatus === "unknown"
          ? "（状态未核验）"
          : handoffRecovering > 0
            ? `（恢复中 ${handoffRecovering}）`
            : ""),
    );
  }
  if (continuations.length > 0) {
    projectionSegments.push(
      `接续 ${continuations.length}` +
        (continuationStatus === "unknown"
          ? "（状态未核验）"
          : continuationRecovering > 0
            ? `（恢复中 ${continuationRecovering}）`
            : ""),
    );
  }
  if (observations.length > 0) {
    projectionSegments.push(`过期观察 ${observations.length}`);
  }
  if (handoffManual > 0 || continuationManual > 0) {
    projectionSegments.push(`需人工处置 ${handoffManual + continuationManual}`);
  }
  if (handoffStatus === "unavailable") projectionSegments.push("交接读取失败");
  if (continuationStatus === "unavailable") projectionSegments.push("接续读取失败");
  if (observationStatus === "unavailable") projectionSegments.push("观察读取失败");
  if (handoffStatus === "legacy") projectionSegments.push("交接旧响应");
  if (continuationStatus === "legacy") projectionSegments.push("接续旧响应");
  if (observationStatus === "legacy") projectionSegments.push("观察旧响应");
  if (handoffStatus === "available" && handoffCount !== handoffs.length) {
    projectionSegments.push(`交接计数不一致（后端 ${handoffCount}/展示 ${handoffs.length}）`);
  }
  if (continuationStatus === "available" && continuationCount !== continuations.length) {
    projectionSegments.push(`接续计数不一致（后端 ${continuationCount}/展示 ${continuations.length}）`);
  }
  if (observationStatus === "available" && observationCount !== observations.length) {
    projectionSegments.push(`观察计数不一致（后端 ${observationCount}/展示 ${observations.length}）`);
  }
  if (handoffStatus === "unknown" && handoffs.length === 0) projectionSegments.push("交接未核验");
  if (continuationStatus === "unknown" && continuations.length === 0) projectionSegments.push("接续未核验");
  if (observationStatus === "unknown" && observations.length === 0) projectionSegments.push("观察未核验");
  const projectionSummaryText = projectionsAllZeroReady
    ? "无待恢复任务"
    : projectionSegments.join(" · ");
  const projectionsAlert = !projectionsAllZeroReady;
  const projectionsUnverified: string[] = [];
  if (handoffStatus === "unknown" && handoffs.length === 0) projectionsUnverified.push("过载让出");
  if (continuationStatus === "unknown" && continuations.length === 0) projectionsUnverified.push("接续");
  if (observationStatus === "unknown" && observations.length === 0) projectionsUnverified.push("过期观察");

  return (
    <div className="v2-chat-queue" data-testid="chat-queue">
      {items.length > 0 && <button
        type="button"
        className="v2-chat-queue-bar"
        onClick={() => setExpanded((v) => !v)}
        data-testid="chat-queue-toggle"
      >
        <span className="v2-chat-queue-bar-icon" aria-hidden="true">▤</span>
        <span>{zh.queueBarTitle(queuedCount)}</span>
        <span className="v2-chat-queue-caret">{expanded ? "▴" : "▾"}</span>
      </button>}
      {humanItems.length > 0 && expanded && (
        <ul className="v2-chat-queue-list" data-testid="chat-queue-list">
          {humanItems.map((it, idx) => {
            const locked = it.status !== "queued";
            return (
              <li key={it.queue_id} className={`v2-chat-queue-item ${it.status}`}>
                <span className="v2-chat-queue-pos">
                  {it.status === "claimed" ? "▶" : `#${idx + 1}`}
                </span>
                <span className="v2-chat-queue-body">
                  {it.attachment_facts?.length ? (
                    <span className="v2-chat-queue-files">
                      {it.attachment_facts.map((fact) => (
                        <span
                          key={fact.ref}
                          className="v2-chat-queue-file"
                          title={zh.queueFile(fact.filename)}
                        >
                          📎 {fact.filename}
                        </span>
                      ))}
                    </span>
                  ) : null}
                  <span className="v2-chat-queue-text" title={it.message}>
                    {it.message || zh.queueAttachmentsOnly}
                  </span>
                </span>
                {locked && (
                  <span className="v2-chat-queue-status" data-testid="chat-queue-status">
                    {statusLabel(it.status)}{zh.queueLockedSuffix}
                  </span>
                )}
                <span className="v2-chat-queue-actions">
                  <button
                    type="button"
                    className="v2-btn ghost"
                    disabled={locked}
                    onClick={() => void act(withdrawQueueTurn, it.queue_id, zh.queueWithdrawn)}
                    data-testid="chat-queue-edit"
                  >
                    {zh.queueEdit}
                  </button>
                  <button
                    type="button"
                    className="v2-btn ghost"
                    disabled={locked}
                    onClick={() => void act(removeQueueTurn, it.queue_id, zh.queueRemoved)}
                    data-testid="chat-queue-remove"
                  >
                    {zh.queueRemove}
                  </button>
                  <button
                    type="button"
                    className="v2-btn ghost"
                    disabled={locked || !canInterject}
                    title={interjectTitle}
                    onClick={() => void act(interjectQueueTurn, it.queue_id)}
                    data-testid="chat-queue-interject"
                  >
                    {zh.queueInterject}
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {systemItems.length > 0 && expanded && (
        <div className="v2-chat-queue-system" data-testid="chat-queue-system-notices">
          <div className="v2-chat-queue-handoff-head">
            <strong>{zh.systemNoticeTitle} · {systemItems.length}</strong>
          </div>
          <div
            className="v2-chat-queue-text"
            data-testid="chat-queue-system-notices-hint"
          >
            {zh.systemNoticeHint}
          </div>
          <ul className="v2-chat-queue-list">
            {systemItems.map((it) => {
              const locked = it.status !== "queued";
              const isResume = it.origin === "escalation_resume";
              return (
                <li key={it.queue_id} className={`v2-chat-queue-item system ${it.status}`}>
                  <span
                    className="v2-chat-queue-status"
                    data-testid="chat-queue-system-status"
                    title={isResume && !locked ? undefined : zh.systemNoticeInsertDisabled}
                  >
                    {systemOriginLabel(it.origin)}
                    {" · "}
                    {it.origin_operation_id || "无请求 ID"}
                    {" · "}
                    {statusLabel(it.status) || (it.status === "queued" ? "等待发送" : it.status)}
                  </span>
                  <span className="v2-chat-queue-actions">
                    {isResume && !locked ? (
                      <button
                        type="button"
                        className="v2-btn ghost"
                        disabled={!canInterject || Boolean(settling || inserting)}
                        title={canInterject ? "将审批结果交给当前任务，不会重放原命令" : interjectTitle}
                        onClick={() => void insertApproval(it.queue_id)}
                        data-testid="chat-queue-approval-interject"
                      >
                        {inserting === it.queue_id ? "提交中…" : zh.queueInterject}
                      </button>
                    ) : null}
                    {isResume && !locked ? (
                      <button
                        type="button"
                        className="v2-btn ghost"
                        disabled={settling === it.queue_id || inserting === it.queue_id}
                        onClick={() => void settleNotice(it.queue_id)}
                        data-testid="chat-queue-system-settle"
                      >
                        {settling === it.queue_id ? zh.systemNoticeSettling : zh.systemNoticeSettle}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="v2-btn ghost"
                      disabled={locked || inserting === it.queue_id || settling === it.queue_id}
                      title="取消该系统通知（人工处置；后端 DELETE /api/v1/chat/queue）"
                      onClick={() => void act(removeQueueTurn, it.queue_id, zh.queueRemoved)}
                      data-testid="chat-queue-system-remove"
                    >
                      {zh.queueRemove}
                    </button>
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {needsProjectionVisibility ? (
        <section
          aria-label="接续与等待恢复"
          data-testid="chat-queue-projections"
          className="v2-continuity-dock"
        >
          <button
            type="button"
            className={`v2-chat-queue-bar v2-continuity-bar${projectionsAlert ? " v2-continuity-bar-alert" : ""}`}
            aria-label="接续与恢复"
            aria-expanded={projectionsExpanded}
            aria-controls="chat-queue-projections-body"
            onClick={() => setProjectionsExpanded((v) => !v)}
            data-testid="chat-queue-projections-toggle"
          >
            <span className="v2-chat-queue-bar-icon" aria-hidden="true">↻</span>
            <span className="v2-continuity-summary" data-testid="chat-queue-projections-summary">
              {projectionSummaryText}
            </span>
            <span className="v2-chat-queue-caret" aria-hidden="true">{projectionsExpanded ? "▴" : "▾"}</span>
          </button>
          <div
            className="v2-continuity-body"
            id="chat-queue-projections-body"
            data-testid="chat-queue-projections-body"
            hidden={!projectionsExpanded}
          >
          <div className="v2-chat-queue-handoff-head">
            <strong>接续与等待恢复</strong>
            <button
              type="button"
              className="v2-btn ghost"
              data-testid="chat-queue-handoff-refresh"
              disabled={!refreshSessionId}
              title={refreshSessionId ? "重新读取后端队列与接续投影" : "当前没有可刷新的会话"}
              onClick={() => { if (refreshSessionId) void refreshQueue(refreshSessionId, true); }}
            >
              刷新
            </button>
          </div>
          {projectionsUnverified.length ? (
            <div role="status" data-testid="chat-queue-projections-unverified">
              投影状态未核验（后端未提供）：{projectionsUnverified.join("、")}；不能确认有无对应恢复项，不以空冒充 0。
            </div>
          ) : null}
        {handoffStatus !== "unknown" || handoffs.length > 0 ? (
        <section aria-label="过载让出与等待恢复" data-testid="chat-queue-handoffs">
          <div className="v2-chat-queue-handoff-head">
            <strong>过载让出 · 等待恢复</strong>
            {handoffStatus === "available" ? (
              <span data-testid="chat-queue-handoff-count">共 {handoffCount} 项</span>
            ) : null}
          </div>
          {handoffStatus === "unavailable" ? (
            <div role="status" data-testid="chat-queue-handoff-unavailable">
              过载让出投影读取失败（后端标注不可用），不能确认有无等待恢复的交接项；请刷新核对。
            </div>
          ) : null}
          {handoffStatus === "legacy" ? (
            <div role="status" data-testid="chat-queue-handoff-legacy">
              当前后端未提供过载让出投影（旧响应），不能确认有无交接项。
            </div>
          ) : null}
          {handoffStatus === "available" && handoffs.length === 0 ? (
            <div data-testid="chat-queue-handoff-empty">当前没有等待恢复的交接项</div>
          ) : null}
          {handoffStatus === "available" && handoffCount !== handoffs.length ? (
            <div role="status" data-testid="chat-queue-handoff-mismatch">
              后端计数 {handoffCount} 与可展示 {handoffs.length} 项不一致，请刷新核对。
            </div>
          ) : null}
          {handoffs.map((row) => {
            const cancellable = HANDOFF_CANCELLABLE_STATES.has(row.state);
            const runEndReason = runEndReasonOf(row);
            return (
              <article
                key={row.queue_id || row.handoff_id}
                className="v2-chat-queue-item handoff"
                data-testid="chat-queue-handoff-row"
              >
                <div data-testid="chat-queue-handoff-reason">
                  原因：{row.reason_code || "未提供"}
                  {row.recovery_condition ? ` · 恢复条件：${row.recovery_condition}` : ""}
                </div>
                <div>
                  状态：{row.state || "未提供"} · 链上接续 {row.attempt} · 启动尝试 {row.start_attempts}
                  {row.retry_after_s !== null ? ` · 供应商 Retry-After ${row.retry_after_s}s` : ""}
                </div>
                <div data-testid="chat-queue-handoff-next">
                  {row.next_recovery_at > 0
                    ? `下次恢复：${fmtEpochSeconds(row.next_recovery_at)}（约 ${Math.round(row.wait_remaining_s)}s 后）`
                    : "下次恢复：无自动恢复时间，需人工处置"}
                </div>
                <div data-testid="chat-queue-handoff-model">
                  请求模型：{row.model || "未提供"}
                  {row.model_source ? `（来源 ${row.model_source}）` : ""} · 实际模型：{actualModelOf(row)}
                  {fallbackLineOf(row)}
                </div>
                <div data-testid="chat-queue-handoff-result">
                  恢复结果：已结算 {row.result_state.settled_count} · 工具回执 {row.result_state.tool_receipts_status} · 未结算 {row.result_state.unsettled.length} · 待收口 {row.result_state.pending_receipt_recovery.length}
                  {runEndReason ? ` · Run 终态 ${runEndReason}` : ""}
                </div>
                <div data-testid="chat-queue-handoff-budget">
                  预算：{row.budget_status} · 任务预算 {row.task_budget_status} · 已用轮次 {row.rounds_used} · 权限 {row.permission_status}
                </div>
                <div data-testid="chat-queue-handoff-refs">
                  原任务：{row.goal_id || "未提供"} / {row.task_id || "未提供"} · 交接 {row.handoff_id || "未提供"} · 队列 {row.queue_id} · 原队列 {row.previous_queue_id || "未提供"} · 原操作 {String(row.original_operation.origin_operation_id ?? "未提供")} · 代次 {row.run_generation || "未提供"}
                </div>
                <div data-testid="chat-queue-handoff-unknown">
                  {row.unknown_fields.length
                    ? `未知字段 ${row.unknown_fields.length} 项：${row.unknown_fields.join(", ")}`
                    : "无未知字段"}
                </div>
                {row.not_recoverable_reasons.length ? (
                  <div data-testid="chat-queue-handoff-not-recoverable">
                    不可自动恢复原因：{row.not_recoverable_reasons.join(", ")}
                  </div>
                ) : null}
                <div className="v2-chat-queue-actions">
                  <button
                    type="button"
                    className="v2-btn ghost"
                    data-testid="chat-queue-handoff-cancel"
                    disabled={!cancellable || cancelling === row.queue_id}
                    title={cancellable
                      ? "取消该交接项（人工处置；后端 DELETE /api/v1/chat/queue）"
                      : "该状态不可取消（已进入发送流程）"}
                    onClick={() => void cancelHandoff(row.queue_id)}
                  >
                    {cancelling === row.queue_id ? "取消中…" : "取消交接（人工处置）"}
                  </button>
                </div>
                <div data-testid="chat-queue-handoff-observation">
                  {handoffObservationLine(row)}
                </div>
                <div data-testid="chat-queue-handoff-continue-note">
                  {hasObservationFacts(row)
                    ? "继续/重新申请：过载账本条目仅作观测/绑定（永不派发）；重新申请的接续入口只接受接续项（origin=run.yield_handoff），本行不提供入口。"
                    : "继续/重新申请：后端未提供观测态与接续入口事实（旧响应）；不渲染入口按钮。"}
                </div>
              </article>
            );
          })}
        </section>
        ) : null}
        {continuationStatus !== "unknown" ? (
        <section aria-label="让出与截断接续" data-testid="chat-queue-continuations">
          <div className="v2-chat-queue-handoff-head">
            <strong>让出 / 截断接续 · 等待恢复</strong>
            {continuationStatus === "available" ? (
              <span data-testid="chat-queue-continuation-count">共 {continuationCount} 项</span>
            ) : null}
          </div>
          {continuationStatus === "unavailable" ? (
            <div role="status" data-testid="chat-queue-continuation-unavailable">
              接续投影读取失败（后端标注不可用），不能确认有无等待恢复的接续项；请刷新核对。
            </div>
          ) : null}
          {continuationStatus === "legacy" ? (
            <div role="status" data-testid="chat-queue-continuation-legacy">
              当前后端未提供接续投影（旧响应），不能确认有无接续项。
            </div>
          ) : null}
          {continuationStatus === "available" && continuations.length === 0 ? (
            <div data-testid="chat-queue-continuation-empty">当前没有等待恢复的接续项</div>
          ) : null}
          {continuationStatus === "available" && continuationCount !== continuations.length ? (
            <div role="status" data-testid="chat-queue-continuation-mismatch">
              后端计数 {continuationCount} 与可展示 {continuations.length} 项不一致，请刷新核对。
            </div>
          ) : null}
          {continuations.map((row) => {
            const cancellable = cancelGate(row);
            const reapply = reapplyGate(row);
            const settle = settleGate(row);
            const goalJump = goalJumpGate(row);
            return (
              <article
                key={row.queue_id || row.handoff_id}
                className="v2-chat-queue-item handoff"
                data-testid="chat-queue-continuation-row"
              >
                <div data-testid="chat-queue-continuation-reason">
                  原因：{row.reason_code || "未提供"}
                  {row.recovery_condition ? ` · 恢复条件：${row.recovery_condition}` : " · 恢复条件：未提供"}
                  {row.final_hold ? " · 终态 HOLD（不再自动重查，需人工处置）" : ""}
                </div>
                <div data-testid="chat-queue-continuation-state">
                  状态：{row.state || "未提供"} · 启动尝试 {row.start_attempts} · 原代次 {row.origin_run_generation || "未提供"} · 通道 {row.ingress_channel || "未提供"}
                  {row.claimed_by ? ` · 领取方 ${row.claimed_by}` : ""}
                  {row.cancelled_by ? ` · 取消方 ${row.cancelled_by}` : ""}
                  {row.reason_codes.length ? ` · 交接原因码 ${row.reason_codes.join(", ")}` : ""}
                </div>
                <div data-testid="chat-queue-continuation-next">
                  {row.next_recovery_at > 0
                    ? `下次恢复：${fmtEpochSeconds(row.next_recovery_at)}（约 ${Math.round(row.wait_remaining_s)}s 后）`
                    : "下次恢复：无自动恢复时间，需人工处置"}
                </div>
                <div data-testid="chat-queue-continuation-budget">
                  轮次预算 {row.round_budget_status} · 已完成轮次 {String(row.rounds_completed)} · 剩余 {String(row.remaining_budget)} · {continuationBudgetLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-obligations">
                  子任务 obligation：{textOf(row.obligations.status)} · 未结算 {row.obligations.outstanding === undefined ? "未提供" : String(row.obligations.outstanding)}
                </div>
                <div data-testid="chat-queue-continuation-result">
                  恢复结果：已结算引用 {row.result_state.settled_refs.length} · 未结算 {row.result_state.unsettled.length} · 待收口 {row.result_state.pending_receipt_recovery.length} · 事件流末序号 {String(row.result_state.stream_last_seq)}
                  {row.result_state.run_error ? ` · run 错误 ${row.result_state.run_error}` : ""}
                </div>
                <div data-testid="chat-queue-continuation-refs">
                  原任务：{row.goal_id || "未提供"} / {row.task_id || "未提供"} · 交接 {row.handoff_id || "未提供"} · 队列 {row.queue_id} · 交接序号 {String(row.handoff_seq)} · 事实指纹 {row.payload_sha256 ? row.payload_sha256.slice(0, 12) : "未提供"}
                </div>
                <div data-testid="chat-queue-continuation-model">
                  {continuationModelLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-original-task">
                  {continuationOriginalTaskLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-receipts">
                  {continuationReceiptsLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-budget-detail">
                  {continuationBudgetDetailLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-recovery">
                  {continuationRecoveryLine(row)}
                </div>
                <div data-testid="chat-queue-continuation-jump">
                  {continuationJumpLine(row, currentSessionId, goalJump)}
                </div>
                <div data-testid="chat-queue-continuation-unknown">
                  {row.unknown_fields.length
                    ? `未知字段 ${row.unknown_fields.length} 项：${row.unknown_fields.join(", ")}`
                    : "无未知字段"}
                </div>
                <div className="v2-chat-queue-actions">
                  <button
                    type="button"
                    className="v2-btn ghost"
                    data-testid="chat-queue-continuation-cancel"
                    disabled={!cancellable || cancelling === row.queue_id}
                    title={cancellable
                      ? "取消该接续项（人工处置；后端 DELETE /api/v1/chat/queue）"
                      : "该状态不可取消（已进入发送流程或已终态）"}
                    onClick={() => void cancelContinuation(row.queue_id)}
                  >
                    {cancelling === row.queue_id ? "取消中…" : "取消接续（人工处置）"}
                  </button>
                  {reapply.ok ? (
                    <button
                      type="button"
                      className="v2-btn ghost"
                      data-testid="chat-queue-continuation-reapply"
                      disabled={reapplying === row.queue_id}
                      title={reapply.reason}
                      onClick={() => void reapplyContinuation(row)}
                    >
                      {reapplying === row.queue_id ? "申请中…" : "重新申请（交回后端重判）"}
                    </button>
                  ) : null}
                  {settle.ok ? (
                    <button
                      type="button"
                      className="v2-btn ghost"
                      data-testid="chat-queue-continuation-settle"
                      disabled={settling === row.queue_id}
                      title={settle.reason}
                      onClick={() => void settleContinuation(row)}
                    >
                      {settling === row.queue_id ? "结清中…" : "已承接结清（absorbed）"}
                    </button>
                  ) : null}
                  {goalJump.ok ? (
                    <button
                      type="button"
                      className="v2-btn ghost"
                      data-testid="chat-queue-continuation-jump-goal"
                      title={goalJump.reason}
                      onClick={() => {
                        mainViewStore.setView("tasks");
                        goalFocusStore.request(goalJump.goalId);
                      }}
                    >
                      在任务中心打开目标详情
                    </button>
                  ) : null}
                </div>
                <div data-testid="chat-queue-continuation-continue-note">
                  {reapply.ok
                    ? `继续/重新申请：${reapply.reason}`
                    : reapply.reason}
                </div>
                {row.recovery?.absorbed?.absorbed ? (
                  <div data-testid="chat-queue-continuation-absorbed">
                    已承接结清：承接代次 {row.recovery.absorbed.by_run_generation || "未提供"}
                    {" · "}目标 {row.recovery.absorbed.goal_id || "未提供"}
                    {row.recovery.absorbed.at > 0
                      ? ` · 结清于 ${fmtEpochSeconds(row.recovery.absorbed.at)}`
                      : ""}
                    {row.recovery.absorbed.evidence ? ` · 证据 ${row.recovery.absorbed.evidence}` : ""}
                    {" · 审计保留，不重放、不启动、不重算预算"}
                  </div>
                ) : null}
                {settle.ok ? (
                  <div data-testid="chat-queue-continuation-settle-note">
                    已承接结清：{settle.reason}
                  </div>
                ) : null}
              </article>
            );
          })}
        </section>
        ) : null}
        {observationStatus !== "unknown" ? (
        <section aria-label="过期观察项" data-testid="chat-queue-observations">
          <div className="v2-chat-queue-handoff-head">
            <strong>过期观察项（未建立交接）</strong>
            {observationStatus === "available" ? (
              <span data-testid="chat-queue-observation-count">共 {observationCount} 项</span>
            ) : null}
          </div>
          {observationStatus === "unavailable" ? (
            <div role="status" data-testid="chat-queue-observation-unavailable">
              过期观察项投影读取失败（后端标注不可用），不能确认有无过期观察项；请刷新核对。
            </div>
          ) : null}
          {observationStatus === "legacy" ? (
            <div role="status" data-testid="chat-queue-observation-legacy">
              当前后端未提供过期观察项投影（旧响应），不能确认有无过期观察项。
            </div>
          ) : null}
          {observationStatus === "available" && observations.length === 0 ? (
            <div data-testid="chat-queue-observation-empty">当前没有过期观察项</div>
          ) : null}
          {observationStatus === "available" && observationCount !== observations.length ? (
            <div role="status" data-testid="chat-queue-observation-mismatch">
              后端计数 {observationCount} 与可展示 {observations.length} 项不一致，请刷新核对。
            </div>
          ) : null}
          {observations.map((row) => (
            <article
              key={row.queue_id}
              className="v2-chat-queue-item handoff"
              data-testid="chat-queue-observation-row"
            >
              <div data-testid="chat-queue-observation-reason">
                状态：{row.state || "未提供"} · 过期原因：{row.reason_code || "未提供"}
                {row.recovery_condition ? ` · 恢复条件：${row.recovery_condition}` : " · 恢复条件：未提供"}
              </div>
              <div data-testid="chat-queue-observation-refs">
                观察项 {row.queue_id} · 基线序号 {row.baseline_seq === null ? "未提供" : row.baseline_seq} · 记录 {fmtEpochSeconds(row.recorded_at) || "未提供"} · 终态 {fmtEpochSeconds(row.terminal_at) || "未提供"}
              </div>
              <div data-testid="chat-queue-observation-model">
                请求模型：{row.model ?? "未提供"} · 实际模型：未提供（该投影无实际模型事实）
              </div>
              <div data-testid="chat-queue-observation-terminal">
                已过期终态：后端取消闸不接受 expired（DELETE 返回 409），因此不提供取消按钮。
              </div>
            </article>
          ))}
        </section>
        ) : null}
          </div>
        </section>
      ) : null}
      {feedback && (
        <div className="v2-chat-queue-feedback" role="status" data-testid="chat-queue-feedback">
          {feedback}
        </div>
      )}
    </div>
  );
}
