// Web V2：流式对话客户端（协议对齐后端 /api/v1/chat/stream：
// data: 帧类型 answer_delta / reasoning_delta / tool_round / tool_result / done(终态) / error(终态)；
// 读流异常 = 连接中断（保留已生成内容，不 throw 穿透）；支持 AbortController 停止）

import type {
  ChatDoneData,
  ChatMessage,
  HistoryMessage,
  HistoryPreviewRef,
  HistoryResponse,
  QueueItem,
  ProviderRetryEvent,
  StreamOutcome,
  ToolCallDelta,
  ToolCallInfo,
  ToolResultEvent,
  ToolRoundEvent,
  UploadResult,
} from "./types";

import { isAuthRequired, reportUnauthorized } from "./authSession";

export interface StreamHandlers {
  onRunStarted?: (data: { session_id?: string; run_generation?: string }) => void;
  onAnswerDelta?: (text: string) => void;
  onReasoningDelta?: (text: string) => void;
  onToolRound?: (data: ToolRoundEvent) => void;
  onToolResult?: (data: ToolResultEvent) => void;
  onProviderRetry?: (data: ProviderRetryEvent) => void;
  onToolCallDeltas?: (deltas: ToolCallDelta[]) => void;
}

export interface StreamChatRequestBody {
  message: string;
  session_id?: string | null;
  model?: string | null;
  model_change?: boolean;
  resume?: boolean;
  run_generation?: string;
  reasoning_mode?: string;
  reasoning_effort?: string | null;
  attachments?: { ref: string }[];
  new_session?: boolean;
  queue_id?: string;
  submission_id?: string;
}

export async function streamChatRequest(
  body: StreamChatRequestBody,
  handlers: StreamHandlers,
  signal?: AbortSignal
): Promise<StreamOutcome> {
  let resp: Response;
  try {
    resp = await fetch("/api/v1/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (isAbort(err)) return { ok: false, errorType: "network", error: { detail: "已停止" }, data: null };
    return { ok: false, errorType: "network", error: { detail: "连接中断，已保留已生成内容" }, data: null };
  }
  reportUnauthorized(resp.status);
  if (!resp.ok || !resp.body || typeof resp.body.getReader !== "function") {
    let data: { detail?: string } | null = null;
    try {
      data = (await resp.json()) as { detail?: string };
    } catch {
      /* ignore */
    }
    // A proxy timeout/5xx or a successful response without a readable stream is
    // not an authoritative admission rejection. Preserve the status for diagnosis.
    const ambiguous = resp.status >= 500 || resp.status === 408 || resp.ok;
    return { ok: false, errorType: ambiguous ? "network" : "http",
      error: data ?? { detail: `HTTP ${resp.status}` }, data: null };
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneData: ChatDoneData | null = null;
  let errorData: { detail?: string; error?: string } | null = null;
  let toolAccum: ToolCallDelta[] = [];
  let finished = false;
  while (!finished) {
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await reader.read();
    } catch (err) {
      if (isAbort(err)) return { ok: false, errorType: "network", error: { detail: "已停止" }, data: null };
      return { ok: false, errorType: "network", error: { detail: "连接中断，已保留已生成内容" }, data: null };
    }
    if (chunk.done) break;
    buffer += decoder.decode(chunk.value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const dataLine = block.split("\n").find((l) => l.startsWith("data: "));
      if (!dataLine) continue;
      let evt: { type?: string; data?: unknown };
      try {
        evt = JSON.parse(dataLine.slice(6)) as { type?: string; data?: unknown };
      } catch {
        continue;
      }
      const d = evt.data as Record<string, unknown> | undefined;
      if (evt.type === "run_started") {
        handlers.onRunStarted?.((d ?? {}) as { session_id?: string; run_generation?: string });
      } else if (evt.type === "answer_delta") handlers.onAnswerDelta?.(String(d?.data ?? ""));
      else if (evt.type === "reasoning_delta") handlers.onReasoningDelta?.(String(d?.data ?? ""));
      else if (evt.type === "tool_round") handlers.onToolRound?.((d ?? {}) as ToolRoundEvent);
      else if (evt.type === "tool_result") handlers.onToolResult?.((d ?? {}) as ToolResultEvent);
      else if (evt.type === "provider_retry") handlers.onProviderRetry?.((d ?? {}) as unknown as ProviderRetryEvent);
      else if (evt.type === "tool_call_deltas" && Array.isArray(d?.deltas)) {
        toolAccum = toolAccum.concat(d.deltas as ToolCallDelta[]);
        handlers.onToolCallDeltas?.(toolAccum);
      } else if (evt.type === "done") {
        doneData = (d as ChatDoneData) ?? {};
        finished = true;
        break;
      } else if (evt.type === "error") {
        errorData = (d as { detail?: string; error?: string }) ?? {};
        finished = true;
        break;
      }
    }
  }
  if (doneData) return { ok: true, errorType: null, error: null, data: doneData };
  if (errorData) return { ok: false, errorType: "engine", error: errorData, data: null };
  return { ok: false, errorType: "network", error: { detail: "连接中断，已保留已生成内容" }, data: null };
}

export function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export async function fetchHistory(
  sessionId: string,
  limit: number,
  offset: number,
  signal?: AbortSignal,
  snapshotRevision?: string,
  original?: HistoryPreviewRef
): Promise<HistoryResponse> {
  if (isAuthRequired()) {
    return { ok: false, error: "会话历史读取失败：登录已失效，请重新登录。", messages: [], has_more: false };
  }
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort, { once: true });
  if (signal?.aborted) controller.abort();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const resp = await fetch(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/messages?limit=${limit}&offset=${offset}${snapshotRevision ? `&snapshot_revision=${encodeURIComponent(snapshotRevision)}` : ""}${original ? `&expected_sha256=${encodeURIComponent(original.sha256)}` : "&compact=true"}`,
      { signal: controller.signal, cache: "no-store" }
    );
    reportUnauthorized(resp.status);
    if (!resp.ok) {
      return {
        ok: false,
        error: resp.status === 401
          ? "会话历史读取失败：登录已失效，请重新登录。"
          : resp.status === 409
            ? "会话历史已变化，请重新读取后继续翻页。"
            : `会话历史读取失败（HTTP ${resp.status}）`,
        messages: [],
        has_more: false,
      };
    }
    let data: Partial<HistoryResponse>;
    try {
      data = (await resp.json()) as Partial<HistoryResponse>;
    } catch {
      return { ok: false, error: "会话历史响应无效", messages: [], has_more: false };
    }
    if (!Array.isArray(data.messages)) {
      return { ok: false, error: "会话历史响应无效", messages: [], has_more: false };
    }
    if (original && (data.verified_sha256 !== original.sha256 || (snapshotRevision && data.revision !== snapshotRevision))) {
      return { ok: false, error: "原文身份无法核验，请重新加载会话。", messages: [], has_more: false };
    }
    return {
      ok: true,
      messages: data.messages,
      has_more: data.has_more === true,
      revision: typeof data.revision === "string" ? data.revision : null,
    };
  } catch {
    return {
      ok: false,
      error: controller.signal.aborted && !signal?.aborted
        ? "会话历史读取超时，请重试。"
        : "会话历史读取失败：网络连接失败",
      messages: [],
      has_more: false,
    };
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", onAbort);
  }
}

/** Optional body-free history probe; old servers and failures fall back to history. */
export async function fetchHistoryRevision(sessionId: string): Promise<string | null> {
  if (isAuthRequired()) return null;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const resp = await fetch(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/history-revision`,
      { signal: controller.signal, cache: "no-store" }
    );
    reportUnauthorized(resp.status);
    if (!resp.ok) return null;
    const data = await resp.json() as { revision?: unknown };
    return typeof data.revision === "string" && data.revision.length > 0 ? data.revision : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

export interface ModelCapability {
  id: string;
  provider: string;
  model: string;
  display_name?: string | null;
  /** §6.3.2 provider display_name（分组标签用；缺省回退 provider id）。 */
  provider_name?: string | null;
  /** §6.3.2 input_modalities（text/image）元数据展示。 */
  input_modalities?: string[];
  context: number;
  max_input_tokens?: number | null;
  max_output_tokens?: number | null;
  cost_tier?: string;
  multimodal?: boolean;
  reasoning_capable: boolean;
  reasoning_control: string;
  reasoning_control_supported: boolean;
  reasoning_can_disable: boolean;
  reasoning_efforts: string[];
  reasoning_default_effort?: string | null;
}

export interface ModelCatalog {
  models: string[];
  current: string | null;
  /** false means current is a preserved session fact absent from the effective registry. */
  currentAvailable?: boolean | null;
  /** §7.5 current_source：session（会话覆盖）/ default（跟随全局默认）。 */
  currentSource?: "session" | "default" | string | null;
  /** §7.5 default：全局配置默认模型（“默认模型”选项标签用）。 */
  default?: string | null;
  catalog: ModelCapability[];
}

export const MODEL_CATALOG_CHANGED_EVENT = "lfl:model-catalog-changed";

export function notifyModelCatalogChanged(): void {
  window.dispatchEvent(new Event(MODEL_CATALOG_CHANGED_EVENT));
}

/** /api/v1/models: ids + mechanical model capability facts; never provider secrets. */
export async function fetchModels(): Promise<ModelCatalog> {
  const empty: ModelCatalog = { models: [], current: null, catalog: [] };
  if (isAuthRequired()) return empty;
  try {
    const resp = await fetch("/api/v1/models");
    reportUnauthorized(resp.status);
    if (!resp.ok) return empty;
    const data = (await resp.json().catch(() => ({}))) as {
      models?: unknown; current?: unknown; current_available?: unknown; catalog?: unknown;
      current_source?: unknown; default?: unknown;
    };
    const catalog = Array.isArray(data.catalog)
      ? data.catalog.filter((item): item is ModelCapability =>
          Boolean(item && typeof item === "object" && typeof (item as ModelCapability).id === "string")
        )
      : [];
    return {
      models: Array.isArray(data.models) ? data.models.map(String).filter(Boolean) : [],
      current: typeof data.current === "string" ? data.current : null,
      currentAvailable: typeof data.current_available === "boolean" ? data.current_available : null,
      currentSource: typeof data.current_source === "string" ? data.current_source : null,
      default: typeof data.default === "string" ? data.default : null,
      catalog,
    };
  } catch {
    return empty;
  }
}

export async function uploadFileBase64(
  filename: string,
  b64: string
): Promise<{ status: number; data: UploadResult }> {
  try {
    const resp = await fetch("/api/v1/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename, data: b64 }),
    });
    const data = (await resp.json().catch(() => ({}))) as UploadResult;
    return { status: resp.status, data };
  } catch {
    return { status: 0, data: { status: "error", detail: "网络连接失败，附件未上传。" } };
  }
}

// ── Human Turn 排队（生成中 cmd/ctrl+Enter 插话；后端 durable 事实）──

// ── V12-D2-01：过载让出（overload handoff）只读投影 ─────────────────────────
// 契约来源（只读核验，B lane-82888688 未提交工作树）：
//   GET /api/v1/chat/queue 顶层恰 7 键：items/count/queued/claimed +
//   overload_handoffs/overload_handoffs_count/overload_handoffs_available
//   （src/llm_loop/web/routes.py:2376-2406）
//   行字段与 unknown 语义：src/llm_loop/web/overload_handoff.py:1366-1483、:176
// 旧响应隔离：后端没有 schema/version 字段，只能以 overload_handoffs_available
//   键是否存在判定；available=false 表示投影读取失败（后端把行置 []），
//   前端不得把它当成「无交接项」。
// 缺失值一律保留后端字面量 "unknown"，不改写为 0/空串。
export type HandoffProjectionStatus = "unknown" | "legacy" | "unavailable" | "available";
export type HandoffUnknown = "unknown";

export interface OverloadHandoffResultState {
  last_receipt: Record<string, unknown>;
  unsettled: unknown[];
  pending_receipt_recovery: unknown[];
  run_end: Record<string, unknown>;
  settled_count: number | HandoffUnknown;
  tool_receipts_status: string;
}

export interface OverloadHandoffRow {
  handoff_id: string;
  queue_id: string;
  session_id: string;
  state: string;
  reason_code: string;
  recovery_condition: string;
  chain_id: string;
  attempt: number;
  start_attempts: number;
  recorded_at: number;
  next_at: number;
  recheck_at: number;
  /** 0 = 无自动恢复时间（终态 HOLD，需人工处置）。 */
  next_recovery_at: number;
  wait_remaining_s: number;
  promoted_at: number;
  claimed_at: number;
  terminal_at: number;
  run_generation: string;
  original_operation: Record<string, unknown>;
  previous_queue_id: string;
  goal_id: string;
  task_id: string;
  goal_task_source: string;
  budget: Record<string, unknown> | null;
  budget_status: string;
  task_budget_status: string;
  rounds: Record<string, unknown>;
  permission: Record<string, unknown>;
  permission_status: string;
  ingress: Record<string, unknown>;
  authorization_kind: string;
  // ── V12-B6（D8 §4.2）：过载账本条目只作观测/绑定；唯一可派发项是接续项 ──
  /** 键缺失 = 旧响应（未提供观测态事实）。 */
  observation_facts_present: boolean;
  observation_only: boolean;
  dispatchable: boolean;
  bound_handoff_seq: number | HandoffUnknown;
  bound_idempotency_key: string;
  observed_at: number;
  unified_continuation: string;
  last_settlement: Record<string, unknown>;
  unsettled: unknown[];
  model: string;
  model_source: string;
  session_model_override: unknown;
  override_strict: boolean;
  fallback_receipt: Record<string, unknown> | null;
  status_code: number | HandoffUnknown;
  provider_code: string;
  abort_reason: string;
  fact_source: string;
  fact_schema: string;
  fact_seq: number | null;
  provider_attempts: number | HandoffUnknown;
  overload_retries_used: number | HandoffUnknown;
  overload_retry_max: number | HandoffUnknown;
  attempt_cap: number | HandoffUnknown;
  retry_after_s: number | null;
  retry_after_status: string;
  retry_after_usable: boolean;
  retry_after_malformed: boolean;
  wait_s: number;
  unfinished_round: number | null;
  rounds_used: number | HandoffUnknown;
  not_recoverable_reasons: string[];
  observation_baseline_seq: number | null;
  run_end: Record<string, unknown>;
  diagnostics: Record<string, unknown>;
  result_state: OverloadHandoffResultState;
  unknown_fields: string[];
}

const HANDOFF_UNKNOWN: HandoffUnknown = "unknown";

function handoffString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}
function handoffNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}
function handoffNumberOrUnknown(value: unknown): number | HandoffUnknown {
  return typeof value === "number" && Number.isFinite(value) ? value : HANDOFF_UNKNOWN;
}
function handoffNullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function handoffRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function handoffNullableRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
function handoffArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}
function handoffStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((x): x is string => typeof x === "string") : [];
}

/** 归一化一行交接事实；无法寻址（缺 queue_id/session_id）时返回 null，不展示半真事实。 */
export function normalizeHandoffRow(raw: unknown): OverloadHandoffRow | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const queueId = handoffString(r.queue_id);
  const sessionId = handoffString(r.session_id);
  if (!queueId || !sessionId) return null;
  const resultState = handoffRecord(r.result_state);
  return {
    handoff_id: handoffString(r.handoff_id),
    queue_id: queueId,
    session_id: sessionId,
    state: handoffString(r.state),
    reason_code: handoffString(r.reason_code),
    recovery_condition: handoffString(r.recovery_condition),
    chain_id: handoffString(r.chain_id),
    attempt: handoffNumber(r.attempt),
    start_attempts: handoffNumber(r.start_attempts),
    recorded_at: handoffNumber(r.recorded_at),
    next_at: handoffNumber(r.next_at),
    recheck_at: handoffNumber(r.recheck_at),
    next_recovery_at: handoffNumber(r.next_recovery_at),
    wait_remaining_s: handoffNumber(r.wait_remaining_s),
    promoted_at: handoffNumber(r.promoted_at),
    claimed_at: handoffNumber(r.claimed_at),
    terminal_at: handoffNumber(r.terminal_at),
    run_generation: handoffString(r.run_generation),
    original_operation: handoffRecord(r.original_operation),
    previous_queue_id: handoffString(r.previous_queue_id),
    goal_id: handoffString(r.goal_id),
    task_id: handoffString(r.task_id),
    goal_task_source: handoffString(r.goal_task_source),
    budget: handoffNullableRecord(r.budget),
    budget_status: handoffString(r.budget_status, HANDOFF_UNKNOWN),
    task_budget_status: handoffString(r.task_budget_status, HANDOFF_UNKNOWN),
    rounds: handoffRecord(r.rounds),
    permission: handoffRecord(r.permission),
    permission_status: handoffString(r.permission_status, HANDOFF_UNKNOWN),
    ingress: handoffRecord(r.ingress),
    authorization_kind: handoffString(r.authorization_kind),
    observation_facts_present: "observation_only" in r || "dispatchable" in r,
    observation_only: r.observation_only === true,
    dispatchable: r.dispatchable === true,
    bound_handoff_seq: handoffNumberOrUnknown(r.bound_handoff_seq),
    bound_idempotency_key: handoffString(r.bound_idempotency_key),
    observed_at: handoffNumber(r.observed_at),
    unified_continuation: handoffString(r.unified_continuation),
    last_settlement: handoffRecord(r.last_settlement),
    unsettled: handoffArray(r.unsettled),
    model: handoffString(r.model),
    model_source: handoffString(r.model_source),
    session_model_override: r.session_model_override ?? null,
    override_strict: r.override_strict === true,
    fallback_receipt: handoffNullableRecord(r.fallback_receipt),
    status_code: handoffNumberOrUnknown(r.status_code),
    provider_code: handoffString(r.provider_code, HANDOFF_UNKNOWN),
    abort_reason: handoffString(r.abort_reason, HANDOFF_UNKNOWN),
    fact_source: handoffString(r.fact_source),
    fact_schema: handoffString(r.fact_schema),
    fact_seq: handoffNullableNumber(r.fact_seq),
    provider_attempts: handoffNumberOrUnknown(r.provider_attempts),
    overload_retries_used: handoffNumberOrUnknown(r.overload_retries_used),
    overload_retry_max: handoffNumberOrUnknown(r.overload_retry_max),
    attempt_cap: handoffNumberOrUnknown(r.attempt_cap),
    retry_after_s: handoffNullableNumber(r.retry_after_s),
    retry_after_status: handoffString(r.retry_after_status, HANDOFF_UNKNOWN),
    retry_after_usable: r.retry_after_usable === true,
    retry_after_malformed: r.retry_after_malformed === true,
    wait_s: handoffNumber(r.wait_s),
    unfinished_round: handoffNullableNumber(r.unfinished_round),
    rounds_used: handoffNumberOrUnknown(r.rounds_used),
    not_recoverable_reasons: handoffStringArray(r.not_recoverable_reasons),
    observation_baseline_seq: handoffNullableNumber(r.observation_baseline_seq),
    run_end: handoffRecord(r.run_end),
    diagnostics: handoffRecord(r.diagnostics),
    result_state: {
      last_receipt: handoffRecord(resultState.last_receipt),
      unsettled: handoffArray(resultState.unsettled),
      pending_receipt_recovery: handoffArray(resultState.pending_receipt_recovery),
      run_end: handoffRecord(resultState.run_end),
      settled_count: handoffNumberOrUnknown(resultState.settled_count),
      tool_receipts_status: handoffString(resultState.tool_receipts_status, HANDOFF_UNKNOWN),
    },
    unknown_fields: handoffStringArray(r.unknown_fields),
  };
}

/** 顶层投影归一化：区分 legacy（后端未提供）/ unavailable（读取失败）/ available（可用）。 */
export function normalizeHandoffProjection(data: Record<string, unknown>): {
  handoffStatus: HandoffProjectionStatus;
  handoffs: OverloadHandoffRow[];
  handoffCount: number;
} {
  if (!("overload_handoffs_available" in data)) {
    return { handoffStatus: "legacy", handoffs: [], handoffCount: 0 };
  }
  const available = data.overload_handoffs_available === true;
  const rawRows = data.overload_handoffs;
  if (!available || !Array.isArray(rawRows)) {
    // 读取失败或形状畸形：fail-closed，绝不以空列表冒充「无交接项」。
    return { handoffStatus: "unavailable", handoffs: [], handoffCount: 0 };
  }
  const rows = rawRows
    .map(normalizeHandoffRow)
    .filter((row): row is OverloadHandoffRow => row !== null);
  const count =
    typeof data.overload_handoffs_count === "number" && Number.isFinite(data.overload_handoffs_count)
      ? data.overload_handoffs_count
      : rows.length;
  return { handoffStatus: "available", handoffs: rows, handoffCount: count };
}

/**
 * 实际模型只来自权威事实：替补回执 `to`（实际派发模型）→ run 终态 `model_used`。
 * 两者都缺即 null —— 绝不以请求模型（row.model，来源 model_source=overload.exhausted:request.model）
 * 冒充实际模型。契约：fallback.py:394-398 fallback_receipt={from,to,reason}；run.end payload.model_used。
 */
export function actualModelOfOverloadRow(
  row: OverloadHandoffRow
): { model: string; source: string } | null {
  const receipt = row.fallback_receipt;
  if (receipt) {
    const to = receipt.to;
    if (typeof to === "string" && to) {
      return { model: to, source: "替补回执 fallback_receipt.to" };
    }
  }
  const used = row.run_end.model_used ?? row.result_state.run_end.model_used;
  if (typeof used === "string" && used) {
    return { model: used, source: "run 终态 model_used" };
  }
  return null;
}

// ── V12-D2-02：让出/截断接续与过期观察项（V12-B5 新增投影）──────────────────
// 契约来源（只读核验，B 未提交工作树 + D7 回执 §4）：
//   GET /api/v1/chat/queue 新增 continuations/continuations_count/continuations_available
//   与 expired_observations/expired_observations_count/expired_observations_available
//   （src/llm_loop/web/routes.py:2416-2476）
//   接续行字段：src/llm_loop/web/yield_continuation.py:689-761（continuation_view）
//   过期观察行字段：routes.py:2426-2456（origin=overload_direct_observation + status=expired）
//   取消闸：cancel_with_item 只允许 queued|handoff_pending（human_turn_queue.py:899-919）；
//   expired 终态不可取消（后端 409）⇒ 前端不渲染取消按钮。
//   接续投影不含模型事实（model/model_policy 未投影）⇒ 不以请求模型冒充实际模型。

export interface ContinuationResultState {
  last_receipt: Record<string, unknown>;
  unsettled: unknown[];
  pending_receipt_recovery: unknown[];
  settled_refs: unknown[];
  stream_last_seq: number | HandoffUnknown;
  run_error: string;
}

/** V12-B6 接续凭据（claim）事实：签发/撤销/消费均为后端权威标记。 */
export interface ContinuationClaim {
  issued: boolean;
  claim_id: string;
  revoked: boolean;
  consumed: boolean;
}

/**
 * V12-B6 `recovery` 块（yield_continuation.py:1133-1157）。
 * `cancel_available` / `reapply_available` 只在后端显式给 true 时为 true（fail-closed）。
 */
export interface ContinuationRecovery {
  state: string;
  final_hold: boolean;
  reason_code: string;
  recovery_condition: string;
  terminal_at: number;
  run_error: string;
  attached: boolean | HandoffUnknown;
  attached_continuation_seq: number | HandoffUnknown;
  claim: ContinuationClaim;
  cancel_available: boolean;
  reapply_available: boolean;
  reapply_endpoint: string;
  reapply_request_count: number;
  /** V13-D2 已承接结清：终态 HOLD 可经 settle 端点记为 absorbed 终态（人工授权）。 */
  settle_available: boolean;
  settle_endpoint: string;
  absorbed: ContinuationAbsorbed;
}

export interface ContinuationAbsorbed {
  absorbed: boolean;
  by_run_generation: string;
  goal_id: string;
  at: number;
  evidence: string;
}

/** 跳转目标：available=true 表示后端已核验存在；"unknown"=未核验（不放假链接）。 */
export interface ContinuationJumpTarget {
  available: boolean | HandoffUnknown;
  target: string;
  reason: string;
}

export interface ContinuationJumpTargets {
  session: ContinuationJumpTarget;
  goal: ContinuationJumpTarget;
}

export interface ContinuationRow {
  handoff_id: string;
  queue_id: string;
  session_id: string;
  kind: string;
  state: string;
  reason_code: string;
  recovery_condition: string;
  /** 终态 HOLD：不再自动重查，需人工处置。 */
  final_hold: boolean;
  handoff_seq: number | HandoffUnknown;
  origin_run_generation: string;
  ingress_channel: string;
  reason_codes: string[];
  rounds_completed: number | HandoffUnknown;
  remaining_budget: number | HandoffUnknown;
  round_budget: Record<string, unknown>;
  round_budget_status: string;
  task_budget: Record<string, unknown>;
  task_budget_status: string;
  goal_id: string;
  task_id: string;
  obligations: Record<string, unknown>;
  recorded_at: number;
  next_at: number;
  recheck_at: number;
  /** 0 = 无自动恢复时间（终态 HOLD，需人工处置）。 */
  next_recovery_at: number;
  wait_remaining_s: number;
  promoted_at: number;
  claimed_at: number;
  claimed_by: string;
  terminal_at: number;
  start_attempts: number;
  cancelled_by: string;
  payload_sha256: string;
  // ── V12-B6 新增事实；键缺失 = 旧响应（null），字面量 "unknown" = 后端标注未知 ──
  /** 模型策略原样透传（yield_continuation.py:1071）。 */
  model_policy: Record<string, unknown> | null;
  model_policy_status: string | null;
  requested_model: string | null;
  session_model_override: unknown;
  override_strict: unknown;
  /** 权威实际模型（接续事实 dispatch_model → 该代次 run.end.model_used）；绝不取 requested_model。 */
  actual_model: string | null;
  actual_model_source: string | null;
  original_task: Record<string, unknown> | null;
  receipts: Record<string, unknown> | null;
  budget: Record<string, unknown> | null;
  recovery: ContinuationRecovery | null;
  jump_targets: ContinuationJumpTargets | null;
  result_state: ContinuationResultState;
  unknown_fields: string[];
}

function handoffNullableString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}
/** 只有后端显式布尔才取值；其余（含缺失/字面量 unknown）一律 unknown，不猜测。 */
function handoffBoolOrUnknown(value: unknown): boolean | HandoffUnknown {
  return typeof value === "boolean" ? value : HANDOFF_UNKNOWN;
}

function normalizeContinuationRecovery(raw: unknown): ContinuationRecovery | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const claim = handoffRecord(r.claim);
  return {
    state: handoffString(r.state),
    final_hold: r.final_hold === true,
    reason_code: handoffString(r.reason_code),
    recovery_condition: handoffString(r.recovery_condition),
    terminal_at: handoffNumber(r.terminal_at),
    run_error: handoffString(r.run_error),
    attached: handoffBoolOrUnknown(r.attached),
    attached_continuation_seq: handoffNumberOrUnknown(r.attached_continuation_seq),
    claim: {
      issued: claim.issued === true,
      claim_id: handoffString(claim.claim_id),
      revoked: claim.revoked === true,
      consumed: claim.consumed === true,
    },
    cancel_available: r.cancel_available === true,
    reapply_available: r.reapply_available === true,
    reapply_endpoint: handoffString(r.reapply_endpoint),
    reapply_request_count: handoffNumber(r.reapply_request_count),
    // V13-D2 已承接结清：与 reapply 同判（终态 HOLD），端点一致才可点；absorbed 终态如实展示。
    settle_available: r.settle_available === true,
    settle_endpoint: handoffString(r.settle_endpoint),
    absorbed: normalizeContinuationAbsorbed(r.absorbed),
  };
}

function normalizeContinuationAbsorbed(raw: unknown): ContinuationAbsorbed {
  const r = handoffRecord(raw);
  return {
    absorbed: r.absorbed === true,
    by_run_generation: handoffString(r.by_run_generation),
    goal_id: handoffString(r.goal_id),
    at: handoffNumber(r.at),
    evidence: handoffString(r.evidence),
  };
}

function normalizeJumpTarget(raw: unknown): ContinuationJumpTarget {
  const r = handoffRecord(raw);
  return {
    available: handoffBoolOrUnknown(r.available),
    target: handoffString(r.target),
    reason: handoffString(r.reason),
  };
}

function normalizeContinuationJumpTargets(raw: unknown): ContinuationJumpTargets | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  return {
    session: normalizeJumpTarget(r.session),
    goal: normalizeJumpTarget(r.goal),
  };
}

/** 归一化一行接续事实；无法寻址（缺 queue_id/session_id）时返回 null，不展示半真事实。 */
export function normalizeContinuationRow(raw: unknown): ContinuationRow | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const queueId = handoffString(r.queue_id);
  const sessionId = handoffString(r.session_id);
  if (!queueId || !sessionId) return null;
  const resultState = handoffRecord(r.result_state);
  return {
    handoff_id: handoffString(r.handoff_id),
    queue_id: queueId,
    session_id: sessionId,
    kind: handoffString(r.kind),
    state: handoffString(r.state),
    reason_code: handoffString(r.reason_code),
    recovery_condition: handoffString(r.recovery_condition),
    final_hold: r.final_hold === true,
    handoff_seq: handoffNumberOrUnknown(r.handoff_seq),
    origin_run_generation: handoffString(r.origin_run_generation),
    ingress_channel: handoffString(r.ingress_channel),
    reason_codes: handoffStringArray(r.reason_codes),
    rounds_completed: handoffNumberOrUnknown(r.rounds_completed),
    remaining_budget: handoffNumberOrUnknown(r.remaining_budget),
    round_budget: handoffRecord(r.round_budget),
    round_budget_status: handoffString(r.round_budget_status, HANDOFF_UNKNOWN),
    task_budget: handoffRecord(r.task_budget),
    task_budget_status: handoffString(r.task_budget_status, HANDOFF_UNKNOWN),
    goal_id: handoffString(r.goal_id, HANDOFF_UNKNOWN),
    task_id: handoffString(r.task_id, HANDOFF_UNKNOWN),
    obligations: handoffRecord(r.obligations),
    recorded_at: handoffNumber(r.recorded_at),
    next_at: handoffNumber(r.next_at),
    recheck_at: handoffNumber(r.recheck_at),
    next_recovery_at: handoffNumber(r.next_recovery_at),
    wait_remaining_s: handoffNumber(r.wait_remaining_s),
    promoted_at: handoffNumber(r.promoted_at),
    claimed_at: handoffNumber(r.claimed_at),
    claimed_by: handoffString(r.claimed_by),
    terminal_at: handoffNumber(r.terminal_at),
    start_attempts: handoffNumber(r.start_attempts),
    cancelled_by: handoffString(r.cancelled_by),
    payload_sha256: handoffString(r.payload_sha256),
    model_policy: handoffNullableRecord(r.model_policy),
    model_policy_status: handoffNullableString(r.model_policy_status),
    requested_model: handoffNullableString(r.requested_model),
    session_model_override: r.session_model_override ?? null,
    override_strict: r.override_strict ?? null,
    actual_model: handoffNullableString(r.actual_model),
    actual_model_source: handoffNullableString(r.actual_model_source),
    original_task: handoffNullableRecord(r.original_task),
    receipts: handoffNullableRecord(r.receipts),
    budget: handoffNullableRecord(r.budget),
    recovery: normalizeContinuationRecovery(r.recovery),
    jump_targets: normalizeContinuationJumpTargets(r.jump_targets),
    result_state: {
      last_receipt: handoffRecord(resultState.last_receipt),
      unsettled: handoffArray(resultState.unsettled),
      pending_receipt_recovery: handoffArray(resultState.pending_receipt_recovery),
      settled_refs: handoffArray(resultState.settled_refs),
      stream_last_seq: handoffNumberOrUnknown(resultState.stream_last_seq),
      run_error: handoffString(resultState.run_error),
    },
    unknown_fields: handoffStringArray(r.unknown_fields),
  };
}

/** 接续投影归一化：legacy（后端未提供）/ unavailable（读取失败）/ available（可用）。 */
export function normalizeContinuationProjection(data: Record<string, unknown>): {
  continuationStatus: HandoffProjectionStatus;
  continuations: ContinuationRow[];
  continuationCount: number;
} {
  if (!("continuations_available" in data)) {
    return { continuationStatus: "legacy", continuations: [], continuationCount: 0 };
  }
  const available = data.continuations_available === true;
  const rawRows = data.continuations;
  if (!available || !Array.isArray(rawRows)) {
    return { continuationStatus: "unavailable", continuations: [], continuationCount: 0 };
  }
  const rows = rawRows
    .map(normalizeContinuationRow)
    .filter((row): row is ContinuationRow => row !== null);
  const count =
    typeof data.continuations_count === "number" && Number.isFinite(data.continuations_count)
      ? data.continuations_count
      : rows.length;
  return { continuationStatus: "available", continuations: rows, continuationCount: count };
}

export interface ExpiredObservationRow {
  queue_id: string;
  session_id: string;
  state: string;
  reason_code: string;
  recovery_condition: string;
  baseline_seq: number | null;
  recorded_at: number;
  terminal_at: number;
  /** 观察项记录的请求模型；后端未提供时为 null（该投影无实际模型事实）。 */
  model: string | null;
}

/** 归一化一行过期观察项；无法寻址时返回 null。 */
export function normalizeExpiredObservationRow(raw: unknown): ExpiredObservationRow | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const queueId = handoffString(r.queue_id);
  const sessionId = handoffString(r.session_id);
  if (!queueId || !sessionId) return null;
  return {
    queue_id: queueId,
    session_id: sessionId,
    state: handoffString(r.state),
    reason_code: handoffString(r.reason_code),
    recovery_condition: handoffString(r.recovery_condition),
    baseline_seq: handoffNullableNumber(r.baseline_seq),
    recorded_at: handoffNumber(r.recorded_at),
    terminal_at: handoffNumber(r.terminal_at),
    model: typeof r.model === "string" && r.model ? r.model : null,
  };
}

/** 过期观察项投影归一化：legacy / unavailable / available。 */
export function normalizeExpiredObservationProjection(data: Record<string, unknown>): {
  observationStatus: HandoffProjectionStatus;
  expiredObservations: ExpiredObservationRow[];
  expiredObservationCount: number;
} {
  if (!("expired_observations_available" in data)) {
    return { observationStatus: "legacy", expiredObservations: [], expiredObservationCount: 0 };
  }
  const available = data.expired_observations_available === true;
  const rawRows = data.expired_observations;
  if (!available || !Array.isArray(rawRows)) {
    return { observationStatus: "unavailable", expiredObservations: [], expiredObservationCount: 0 };
  }
  const rows = rawRows
    .map(normalizeExpiredObservationRow)
    .filter((row): row is ExpiredObservationRow => row !== null);
  const count =
    typeof data.expired_observations_count === "number" &&
    Number.isFinite(data.expired_observations_count)
      ? data.expired_observations_count
      : rows.length;
  return { observationStatus: "available", expiredObservations: rows, expiredObservationCount: count };
}

export interface QueueListResponse {
  items: QueueItem[];
  count: number;
  queued: number;
  claimed: number;
  /** 过载让出投影状态；legacy=旧响应未提供，unavailable=读取失败，available=可用。 */
  handoffStatus: HandoffProjectionStatus;
  handoffs: OverloadHandoffRow[];
  handoffCount: number;
  /** 让出/截断接续投影状态（V12-B5）。 */
  continuationStatus: HandoffProjectionStatus;
  continuations: ContinuationRow[];
  continuationCount: number;
  /** 过期观察项投影状态（V12-B5）。 */
  observationStatus: HandoffProjectionStatus;
  expiredObservations: ExpiredObservationRow[];
  expiredObservationCount: number;
}

/** 队列状态列表（FIFO 序；仅活跃项 queued/claimed）+ 过载让出只读投影 */
export async function fetchQueueList(sessionId: string, signal?: AbortSignal): Promise<QueueListResponse | null> {
  if (isAuthRequired()) return null;
  try {
    const resp = await fetch(`/api/v1/chat/queue?session_id=${encodeURIComponent(sessionId)}`, { signal });
    if (signal?.aborted) return null;
    reportUnauthorized(resp.status);
    if (!resp.ok) return null;
    const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
    if (signal?.aborted || !Array.isArray(data.items)) return null;
    return {
      items: data.items as QueueItem[],
      count: typeof data.count === "number" ? data.count : 0,
      queued: typeof data.queued === "number" ? data.queued : 0,
      claimed: typeof data.claimed === "number" ? data.claimed : 0,
      ...normalizeHandoffProjection(data),
      ...normalizeContinuationProjection(data),
      ...normalizeExpiredObservationProjection(data),
    };
  } catch {
    return null;
  }
}

export interface QueueEnqueueResponse {
  ok: boolean;
  status: number;
  queue_id?: string;
  position?: number;
  error?: string;
  detail?: string;
}

export interface QueueActionResponse {
  ok: boolean;
  status: number;
  item?: QueueItem;
  queue_id?: string;
  state?: string;
  error?: string;
  detail?: string;
}

/** 入队一条 human turn（冻结 message/attachments/model/effort） */
export async function enqueueQueueMessage(
  sessionId: string,
  message: string,
  attachments: { ref: string }[],
  model: string | null,
  reasoningEffort: string | null,
  reasoningMode: string | null,
  modelChange = false
): Promise<QueueEnqueueResponse> {
  try {
    const resp = await fetch("/api/v1/chat/queue", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        message,
        attachments,
        model: model || undefined,
        model_change: modelChange || undefined,
        reasoning_effort: reasoningEffort || undefined,
        reasoning_mode: reasoningMode || "auto",
      }),
    });
    const data = (await resp.json().catch(() => ({}))) as {
      queue_id?: string;
      position?: number;
      error?: string;
      detail?: string;
    };
    return { ok: resp.ok, status: resp.status, ...data };
  } catch {
    return { ok: false, status: 0, error: "network", detail: "网络连接失败，排队未成功。" };
  }
}

/** 取消排队项（仅 queued 可取消）；成功时返回冻结原文供“撤回编辑”恢复。 */
export async function cancelQueueItem(
  sessionId: string,
  queueId: string
): Promise<QueueActionResponse> {
  try {
    const resp = await fetch("/api/v1/chat/queue", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, queue_id: queueId }),
    });
    const data = (await resp.json().catch(() => ({}))) as Partial<QueueActionResponse>;
    return { ok: resp.ok, status: resp.status, ...data };
  } catch {
    return {
      ok: false,
      status: 0,
      error: "network",
      detail: "网络连接失败，未能撤回排队消息。",
    };
  }
}

/**
 * V12-B6 接续项「重新申请」的唯一幂等入口（routes.py:2567-2651）。
 * 语义（后端权威）：只把**终态 HOLD** 的接续项交回既有 bounded tick 按同一权威事实重判；
 * 不新建接续项、不签发凭据、不结算、不重放、不启动 run。幂等键 = `handoff_id`。
 * 状态码：202 已受理（真正执行在 bounded tick）/ 404 不存在 / 409 状态冲突 /
 * 503 账本不可读或持久化不确定（未受理、未改变任何状态）/ 401·403 路由级鉴权。
 */
export const CONTINUATION_RECHECK_ENDPOINT = "/api/v1/chat/queue/continuation/recheck";

export interface ContinuationRecheckResponse {
  ok: boolean;
  status: number;
  /** 只有 2xx 且后端显式 accepted=true 才为 true；其余一律未受理。 */
  accepted: boolean;
  already_requested: boolean;
  queue_id: string;
  handoff_id: string;
  state: string;
  hold_reason: string;
  recheck_at: number;
  error: string;
  reason_code: string;
  detail: string;
}

/** 重新申请（幂等键 = handoff_id）；缺任一权威标识即不发请求（不发送注定非法的请求）。 */
export async function recheckContinuation(
  sessionId: string,
  queueId: string,
  handoffId: string
): Promise<ContinuationRecheckResponse> {
  const base: ContinuationRecheckResponse = {
    ok: false,
    status: 0,
    accepted: false,
    already_requested: false,
    queue_id: queueId,
    handoff_id: handoffId,
    state: "",
    hold_reason: "",
    recheck_at: 0,
    error: "",
    reason_code: "",
    detail: "",
  };
  if (!sessionId || !queueId || !handoffId) {
    return {
      ...base,
      error: "invalid_request",
      detail: "缺少会话/队列/交接标识，未发送重新申请请求。",
    };
  }
  try {
    const resp = await fetch(CONTINUATION_RECHECK_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, queue_id: queueId, handoff_id: handoffId }),
    });
    reportUnauthorized(resp.status);
    const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
    return {
      ...base,
      ok: resp.ok,
      status: resp.status,
      accepted: resp.ok && data.accepted === true,
      already_requested: data.already_requested === true,
      queue_id: handoffString(data.queue_id, queueId),
      handoff_id: handoffString(data.handoff_id, handoffId),
      state: handoffString(data.state),
      hold_reason: handoffString(data.hold_reason),
      recheck_at: handoffNumber(data.recheck_at),
      error: handoffString(data.error),
      reason_code: handoffString(data.reason_code),
      detail: handoffString(data.detail),
    };
  } catch {
    return {
      ...base,
      error: "network",
      detail: "网络连接失败，重新申请未送达；状态未知，请刷新核对。",
    };
  }
}

export const CONTINUATION_SETTLE_ENDPOINT = "/api/v1/chat/queue/continuation/settle";
export const NOTIFICATION_SETTLE_ENDPOINT = "/api/v1/chat/queue/notification/settle";

export interface NotificationSettleResponse {
  ok: boolean;
  status: number;
  /** 只有 2xx 且后端显式 served=true 才为 true；其余一律未生效（零写入）。 */
  served: boolean;
  already_served: boolean;
  queue_id: string;
  request_id: string;
  state: string;
  served_receipt_id: string;
  served_at: number;
  error: string;
  reason_code: string;
  detail: string;
}

/** 系统通知（escalation_resume）「已生效」的机械对账响应解析。 */
export async function settleNotification(
  sessionId: string,
  queueId: string
): Promise<NotificationSettleResponse> {
  const base: NotificationSettleResponse = {
    ok: false,
    status: 0,
    served: false,
    already_served: false,
    queue_id: queueId,
    request_id: "",
    state: "",
    served_receipt_id: "",
    served_at: 0,
    error: "",
    reason_code: "",
    detail: "",
  };
  if (!sessionId || !queueId) {
    return { ...base, error: "invalid_request", detail: "缺少会话/队列 ID，未发送生效请求。" };
  }
  try {
    const resp = await fetch(NOTIFICATION_SETTLE_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, queue_id: queueId }),
    });
    reportUnauthorized(resp.status);
    const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
    return {
      ...base,
      ok: resp.ok,
      status: resp.status,
      served: resp.ok && data.served === true,
      already_served: data.already_served === true,
      queue_id: handoffString(data.queue_id, queueId),
      request_id: handoffString(data.request_id),
      state: handoffString(data.state),
      served_receipt_id: handoffString(data.served_receipt_id),
      served_at: handoffNumber(data.served_at),
      error: handoffString(data.error),
      reason_code: handoffString(data.reason_code),
      detail: handoffString(data.detail),
    };
  } catch {
    return { ...base, error: "network", detail: "网络连接失败，生效请求未送达；状态未知，请刷新核对。" };
  }
}

export interface ContinuationSettleResponse {
  ok: boolean;
  status: number;
  /** 只有 2xx 且后端显式 absorbed=true 才为 true；其余一律未结清。 */
  absorbed: boolean;
  already_absorbed: boolean;
  queue_id: string;
  handoff_id: string;
  state: string;
  absorbed_by_run_generation: string;
  absorbed_at: number;
  error: string;
  reason_code: string;
  detail: string;
}

/**
 * 已承接结清（幂等键 = handoff_id）：把终态 HOLD 且无未结算面的接续项记为由新 run
 * 承接（absorbed 终态）。承接代次取点击瞬间的 active run（与 steerAllQueued 同口径）；
 * goal 绑定取投影 row 顶层 goal_id（后端六道机械前置再核，任一不满足即 409 零写入）。
 */
export async function settleContinuation(
  sessionId: string,
  queueId: string,
  handoffId: string,
  absorbedByRunGeneration: string,
  absorbedGoalId: string
): Promise<ContinuationSettleResponse> {
  const base: ContinuationSettleResponse = {
    ok: false,
    status: 0,
    absorbed: false,
    already_absorbed: false,
    queue_id: queueId,
    handoff_id: handoffId,
    state: "",
    absorbed_by_run_generation: "",
    absorbed_at: 0,
    error: "",
    reason_code: "",
    detail: "",
  };
  if (!sessionId || !queueId || !handoffId || !absorbedByRunGeneration || !absorbedGoalId) {
    return {
      ...base,
      error: "invalid_request",
      detail: "缺少会话/队列/交接/承接代次/目标绑定，未发送结清请求。",
    };
  }
  try {
    const resp = await fetch(CONTINUATION_SETTLE_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        queue_id: queueId,
        handoff_id: handoffId,
        absorbed_by_run_generation: absorbedByRunGeneration,
        absorbed_goal_id: absorbedGoalId,
      }),
    });
    reportUnauthorized(resp.status);
    const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
    return {
      ...base,
      ok: resp.ok,
      status: resp.status,
      absorbed: resp.ok && data.absorbed === true,
      already_absorbed: data.already_absorbed === true,
      queue_id: handoffString(data.queue_id, queueId),
      handoff_id: handoffString(data.handoff_id, handoffId),
      state: handoffString(data.state),
      absorbed_by_run_generation: handoffString(data.absorbed_by_run_generation),
      absorbed_at: handoffNumber(data.absorbed_at),
      error: handoffString(data.error),
      reason_code: handoffString(data.reason_code),
      detail: handoffString(data.detail),
    };
  } catch {
    return {
      ...base,
      error: "network",
      detail: "网络连接失败，结清未送达；状态未知，请刷新核对。",
    };
  }
}

/** 将一条 queued 消息交给当前 run，在下一个安全模型决策边界接收。 */
export async function interjectQueueItem(
  sessionId: string,
  queueId: string,
  runGeneration: string
): Promise<QueueActionResponse> {
  try {
    const resp = await fetch("/api/v1/chat/queue/interject", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        queue_id: queueId,
        run_generation: runGeneration,
      }),
    });
    const data = (await resp.json().catch(() => ({}))) as Partial<QueueActionResponse>;
    return { ok: resp.ok, status: resp.status, ...data };
  } catch {
    return {
      ok: false,
      status: 0,
      error: "network",
      detail: "网络连接失败，消息仍保留在排队中。",
    };
  }
}

/** 原子领取队首 queued 项（多标签并发只有一个成功）；null=队空 */
export async function claimNextQueued(sessionId: string): Promise<QueueItem | null> {
  try {
    const resp = await fetch("/api/v1/chat/queue/dispatch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    if (!resp.ok) return null;
    const data = (await resp.json().catch(() => ({}))) as { claimed?: QueueItem | null };
    return data.claimed ?? null;
  } catch {
    return null;
  }
}

/** 领取方回滚：claimed → queued（保持 FIFO 位置；session_busy 等无法发起时用） */
export async function releaseQueueItem(sessionId: string, queueId: string): Promise<void> {
  try {
    await fetch("/api/v1/chat/queue/release", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, queue_id: queueId }),
    });
  } catch {
    // fail-open：release 失败由后端 reaper 兜底（悬挂 claimed 超时回滚）
  }
}

/** 历史 tool_calls 归一化：后端存储为 OpenAI 嵌套格式 {function:{name,arguments}}，
 * 前端 ToolCallInfo 为扁平 {id,name,arguments}——统一（arguments 字符串→对象） */
function normalizeToolCalls(raw: unknown): ToolCallInfo[] | null {
  if (!Array.isArray(raw)) return null;
  const out: ToolCallInfo[] = [];
  for (const tc of raw) {
    if (!tc || typeof tc !== "object") continue;
    const r = tc as Record<string, unknown>;
    let id = typeof r.id === "string" ? r.id : "";
    let name = "";
    let args: Record<string, unknown> = {};
    if (r.function && typeof r.function === "object") {
      const fn = r.function as Record<string, unknown>;
      name = typeof fn.name === "string" ? fn.name : "";
      const rawArgs = fn.arguments;
      if (typeof rawArgs === "string") {
        try {
          const parsed = JSON.parse(rawArgs);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) args = parsed;
        } catch {
          args = { _raw: rawArgs };
        }
      } else if (rawArgs && typeof rawArgs === "object") {
        args = rawArgs as Record<string, unknown>;
      }
    } else {
      name = typeof r.name === "string" ? r.name : "";
      const a = r.arguments;
      if (typeof a === "string") {
        try {
          const parsed = JSON.parse(a);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) args = parsed;
        } catch {
          args = { _raw: a };
        }
      } else if (a && typeof a === "object") {
        args = a as Record<string, unknown>;
      }
    }
    if (!id && name) id = name;
    out.push({ id, name, arguments: args, status: typeof r.status === "string" ? r.status : undefined });
  }
  return out.length > 0 ? out : null;
}

/** 历史消息 → 渲染消息（tool 回执按角色呈现；tool_calls 透传；M51/M52 模型+token 页脚数据） */
export function toChatMessage(m: HistoryMessage): ChatMessage {
  return {
    role: m.role as ChatMessage["role"],
    historyPreview: m.history_preview ?? null,
    sourceIndex: typeof m.index === "number" && m.index >= 0 ? m.index : undefined,
    content: m.content ?? "",
    attachments: Array.isArray(m.attachments) ? m.attachments : [],
    reasoningContent: m.reasoning_content ?? null,
    toolCalls: normalizeToolCalls(m.tool_calls),
    toolCallId: m.tool_call_id ?? null,
    toolName: m.tool_name ?? null,
    toolStatus: m.status ?? null,
    toolDurationMs: typeof m.duration_ms === "number" ? m.duration_ms : null,
    note: buildAssistantNote({
      fallback_receipt: m.fallback_receipt ?? null,
      reasoning_mode: m.reasoning_mode ?? undefined,
      reasoning_capable: m.reasoning_capable ?? undefined,
      reasoning_control: m.reasoning_control ?? undefined,
      reasoning_supported: m.reasoning_supported ?? undefined,
      reasoning_effective: m.reasoning_effective ?? undefined,
      reasoning_tokens: m.reasoning_tokens ?? null,
    }),
    model_used: m.model_used ?? "",
    tokens_in: m.tokens_in ?? 0,
    tokens_out: m.tokens_out ?? 0,
    tokens_cache_hit: m.tokens_cache_hit ?? 0,
    ts: typeof m.ts === "number" ? m.ts : 0,
    originLayer: typeof m.origin_layer === "string" ? m.origin_layer : "",
    programOrigin: m.program_origin === true,
    ingressChannel: typeof m.ingress_channel === "string" ? m.ingress_channel : "",
  };
}

/** done 终态 → 助手消息注释（模型/token 页脚由 MessageItem 结构化渲染，此处不含） */
export function buildAssistantNote(data: ChatDoneData): string | null {
  const note: string[] = [];
  const outputTruncated = data.provider_output_truncated ?? data.truncated ?? false;
  if (outputTruncated) note.push("（回答被截断，已有输出保留在对话中。发送“继续”可让模型接着输出。）");
  else if (data.run_incomplete) note.push("（本轮未完整收口，请查看具体原因。）");
  if (data.verification_note) note.push(data.verification_note);
  if (data.continuation_notice) note.push(data.continuation_notice);
  if (data.fallback_receipt) {
    const from = data.fallback_receipt.from ?? "";
    const to = data.fallback_receipt.to ?? "";
    const reason = data.fallback_receipt.reason ?? "";
    note.push(`模型回退：${from || "未知"} → ${to || "未知"}${reason ? `（${reason}）` : ""}`);
  }
  if (data.reasoning_mode || data.reasoning_control || data.reasoning_capable !== undefined) {
    const parts = [
      `mode=${data.reasoning_mode ?? "unknown"}`,
      `control=${data.reasoning_control ?? "unknown"}`,
      `capable=${String(data.reasoning_capable ?? false)}`,
      `supported=${String(data.reasoning_supported ?? false)}`,
      `effective=${String(data.reasoning_effective ?? false)}`,
    ];
    if (data.reasoning_tokens != null) parts.push(`tokens=${data.reasoning_tokens}`);
    note.push(`推理状态：${parts.join(" · ")}`);
  }
  return note.length > 0 ? note.join("\n") : null;
}

/** token 可读格式化（对齐 feishu 页脚 k 单位：12345 → 12.3k） */
export function formatTokens(n: number | undefined | null): string {
  const v = Number(n ?? 0);
  if (v >= 1000) {
    const k = v / 1000;
    return `${k >= 100 ? Math.round(k) : Math.round(k * 10) / 10}k`;
  }
  return String(v);
}

/** 后台 run 状态查询（EVO 后台 run）：running/done + 起止时间（前端刷新/切换后恢复可见性）. */
export interface StreamStatus {
  running: boolean;
  /** Exact BackgroundRunner generation. Resume must bind this value; never attach by session id alone. */
  run_generation?: string;
  detail?: string;
  started_at?: number;
  finished_at?: number | null;
}

export interface SubmissionReceipt {
  session_id: string;
  run_generation: string;
  submission_id: string;
}

export async function fetchSubmissionStatus(
  submissionId: string, sessionId: string | null, signal?: AbortSignal,
): Promise<SubmissionReceipt | null> {
  if (isAuthRequired()) return null;
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) abort();
  const timeout = window.setTimeout(abort, 4000);
  try {
    const query = new URLSearchParams({ submission_id: submissionId });
    if (sessionId) query.set("session_id", sessionId);
    const resp = await fetch(`/api/v1/chat/stream/submission-status?${query}`, { signal: controller.signal, cache: "no-store" });
    reportUnauthorized(resp.status);
    if (!resp.ok) return null;
    const data = await resp.json();
    if (data?.state !== "active" || data.submission_id !== submissionId ||
        typeof data.session_id !== "string" || !data.session_id ||
        (sessionId && data.session_id !== sessionId) ||
        typeof data.run_generation !== "string" || !data.run_generation) return null;
    return data as SubmissionReceipt;
  } catch {
    return null;
  } finally {
    window.clearTimeout(timeout);
    signal?.removeEventListener("abort", abort);
  }
}

export async function fetchStreamStatus(sessionId: string): Promise<StreamStatus | null> {
  if (isAuthRequired()) return null;
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 4000);
  try {
    const resp = await fetch(`/api/v1/chat/stream/status?session_id=${encodeURIComponent(sessionId)}`, { signal: controller.signal, cache: "no-store" });
    reportUnauthorized(resp.status);
    if (!resp.ok) return null;
    const data = await resp.json();
    return typeof data?.running === "boolean" ? data as StreamStatus : null;
  } catch {
    return null; // unavailable is UNKNOWN, never proof of termination
  } finally {
    window.clearTimeout(timeout);
  }
}
