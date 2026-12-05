// V12-D2-03：B6 最终接口接线（模型事实/原任务/回执/预算/恢复/jump_targets/过载观测态
// + 真实幂等「重新申请」入口）。契约来源（只读核验，B6 未提交工作树 + D9 回执 §5）：
//   POST /api/v1/chat/queue/continuation/recheck：routes.py:2567-2651；schemas.py:136-146
//     （body=session_id/queue_id/handoff_id(min_length=1)；202 已受理 / 404 / 409 / 503 / 401·403）
//   request_continuation_recheck：human_turn_queue.py:2110-2172
//     （幂等键=handoff_id；仅 handoff_pending；final_hold 或 recheck_at<=now → already_requested；
//      persist 失败回滚 → 503，未受理未改状态）
//   continuation_view：yield_continuation.py:951-1186（model_policy/status、actual_model/source、
//     original_task、receipts、budget、recovery、jump_targets、unknown_fields）
//   overload_handoff_view：overload_handoff.py:1320-1457（observation_only/dispatchable/
//     bound_handoff_seq/bound_idempotency_key/observed_at/unified_continuation）
//   取消闸：human_turn_queue.py:912-932（仅 queued|handoff_pending）
//   D9 §5：UI-13 调整/保存/恢复默认 = BLOCKED（本批不提供写入口）→ 前端不得伪造控件
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { conversationStore } from "./core/conversation";
import {
  CONTINUATION_RECHECK_ENDPOINT,
  fetchQueueList,
  normalizeContinuationRow,
  normalizeHandoffRow,
  recheckContinuation,
} from "./core/chat";
import { clearAuthRequired } from "./core/authSession";
import { sessionStore } from "./core/stores";

/** B6 continuation_view 的真实行形状（含本轮新增块；字段名/类型逐项对齐）。 */
function b6Row(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    handoff_id: "yc-b6",
    queue_id: "qc-b6",
    session_id: "s1",
    kind: "run.yield_handoff",
    state: "handoff_pending",
    reason_code: "yield_continuation_round_budget_exhausted",
    recovery_condition: "原轮次预算扣除已用轮次后无余量；不得靠新 run 刷新，需人工处置。",
    final_hold: true,
    handoff_seq: 77,
    origin_run_generation: "gen-9",
    ingress_channel: "web",
    reason_codes: ["round_budget_exhausted"],
    rounds_completed: 40,
    remaining_budget: 0,
    round_budget: { status: "known", max_iterations: 40, source: "runtime_override", runtime_override: true },
    round_budget_status: "known",
    task_budget: {
      status: "known",
      phase: "active",
      numeric_status: "known",
      remaining: 120,
      outstanding_or_unknown: 0,
      over_limit_dimensions: [],
      budget_id: "B1",
      revision: 3,
    },
    task_budget_status: "known",
    goal_id: "GOAL-9",
    task_id: "TASK-9",
    obligations: { status: "known", outstanding: 0 },
    recorded_at: 2000,
    next_at: 0,
    recheck_at: 0,
    next_recovery_at: 0,
    wait_remaining_s: 0,
    promoted_at: 0,
    claimed_at: 0,
    claimed_by: "",
    terminal_at: 0,
    start_attempts: 1,
    cancelled_by: "",
    payload_sha256: "abcdef0123456789abcdef",
    model_policy: { status: "known", model_label: "glm/glm-5.3" },
    model_policy_status: "known",
    requested_model: "glm/glm-5.3",
    session_model_override: false,
    override_strict: false,
    actual_model: "unknown",
    actual_model_source: "unknown",
    original_task: {
      goal_id: "GOAL-9",
      task_id: "TASK-9",
      reason_codes: ["round_budget_exhausted"],
      rounds_completed: 40,
      origin_run_generation: "gen-9",
      progress_evidence: { tools: 3 },
      handoff_created_at: 2000,
    },
    receipts: {
      settlement_status: "known",
      last_receipt: {},
      unsettled: [],
      pending_receipt_recovery: [],
      settled_refs: ["r1"],
      stream_last_seq: 120,
      blocked_tool_declarations: [],
      blocked_receipts_durable: true,
      truncated_remainder: "unknown",
      truncation: { scope: "final_answer", fact_seq: 12 },
      overload: {},
      attached_blocked_receipt_count: 0,
      attached_fresh_readback: true,
    },
    budget: {
      round_status: "known",
      round_max_iterations: 40,
      round_source: "runtime_override",
      round_runtime_override: true,
      rounds_completed: 40,
      rounds_remaining: 0,
      no_fixed_round_limit: false,
      effective_round_budget: 40,
      budget_resolution: "original_minus_used",
      budget_reset_allowed: false,
      resumes_unfinished_only: true,
      task_status: "known",
      task_budget_id: "B1",
      task_phase: "active",
      task_stop_reason: "",
      output_budget: "not_provided_by_handoff_facts",
    },
    recovery: {
      state: "handoff_pending",
      final_hold: true,
      reason_code: "yield_continuation_round_budget_exhausted",
      recovery_condition: "原轮次预算扣除已用轮次后无余量；不得靠新 run 刷新，需人工处置。",
      terminal_at: 0,
      run_error: "",
      attached: false,
      attached_continuation_seq: "unknown",
      claim: { issued: false, claim_id: "", revoked: false, consumed: false },
      cancel_available: true,
      reapply_available: true,
      reapply_endpoint: "/api/v1/chat/queue/continuation/recheck",
      reapply_request_count: 0,
    },
    jump_targets: {
      session: { available: true, target: "/api/v1/sessions/s1/messages", reason: "" },
      goal: { available: true, target: "/api/v1/task-center/goals/GOAL-9", reason: "" },
    },
    result_state: {
      last_receipt: {},
      unsettled: [],
      pending_receipt_recovery: [],
      settled_refs: ["r1"],
      stream_last_seq: 120,
      run_error: "",
    },
    unknown_fields: ["actual_model", "actual_model_source"],
    ...over,
  };
}

/** B6 overload_handoff_view 的真实行形状（含观测化字段）。 */
function b6HandoffRow(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    handoff_id: "oh-b6",
    queue_id: "qh-b6",
    session_id: "s1",
    state: "handoff_pending",
    reason_code: "overload_observation_bound_to_yield_handoff",
    recovery_condition: "已绑定权威 run.yield_handoff；本行只作观测，永不派发。",
    chain_id: "c1",
    attempt: 1,
    start_attempts: 1,
    recorded_at: 1000,
    next_at: 0,
    recheck_at: 0,
    next_recovery_at: 0,
    wait_remaining_s: 0,
    promoted_at: 0,
    claimed_at: 0,
    terminal_at: 0,
    run_generation: "gen-1",
    original_operation: {},
    previous_queue_id: "",
    goal_id: "GOAL-9",
    task_id: "TASK-9",
    goal_task_source: "",
    budget: null,
    budget_status: "unknown",
    task_budget_status: "unknown",
    rounds: {},
    permission: {},
    permission_status: "unknown",
    ingress: {},
    authorization_kind: "",
    observation_only: true,
    dispatchable: false,
    bound_handoff_seq: 77,
    bound_idempotency_key: "key-abcdef0123456789",
    observed_at: 1500,
    unified_continuation: "run.yield_handoff",
    last_settlement: {},
    unsettled: [],
    model: "glm/glm-5.3",
    model_source: "overload.exhausted:request.model",
    session_model_override: null,
    override_strict: false,
    fallback_receipt: null,
    status_code: 529,
    provider_code: "unknown",
    abort_reason: "unknown",
    fact_source: "",
    fact_schema: "",
    fact_seq: 5,
    provider_attempts: 3,
    overload_retries_used: 2,
    overload_retry_max: 2,
    attempt_cap: 3,
    retry_after_s: null,
    retry_after_status: "unknown",
    retry_after_usable: false,
    retry_after_malformed: false,
    wait_s: 0,
    unfinished_round: null,
    rounds_used: 8,
    not_recoverable_reasons: [],
    observation_baseline_seq: 4,
    run_end: {},
    diagnostics: {},
    result_state: {
      last_receipt: {},
      unsettled: [],
      pending_receipt_recovery: [],
      run_end: {},
      settled_count: "unknown",
      tool_receipts_status: "unknown",
    },
    unknown_fields: [],
    ...over,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function installFetch(action: (url: string, init?: RequestInit) => Response | undefined) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const response = action(url, init);
    if (response) return response;
    if (url.includes("/api/v1/chat/queue?")) return jsonResponse({ items: [], count: 0, queued: 0, claimed: 0 });
    return jsonResponse({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function setContinuations(rows: Record<string, unknown>[]) {
  conversationStore.setState({
    queueItems: [],
    continuations: rows as never,
    continuationsStatus: "available",
    continuationsCount: rows.length,
  });
}

beforeEach(() => {
  localStorage.clear();
  clearAuthRequired();
  sessionStore.setCurrentSession("s1");
  conversationStore.setState({
    messages: [],
    composerPrefill: null,
    streaming: false,
    backgroundRunning: false,
    activeRunGeneration: null,
    streamingIndex: -1,
    queueItems: [],
    lastError: null,
    overloadHandoffs: [],
    overloadHandoffsStatus: "unknown",
    overloadHandoffsCount: 0,
    continuations: [],
    continuationsStatus: "unknown",
    continuationsCount: 0,
    expiredObservations: [],
    observationsStatus: "unknown",
    expiredObservationsCount: 0,
  });
});

afterEach(() => {
  cleanup();
  clearAuthRequired();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("V12-D2-03 读取契约：B6 接续行事实", () => {
  it("透传 model_policy/status、actual_model/source、original_task、receipts、budget、recovery、jump_targets", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        continuations: [b6Row()],
        continuations_count: 1,
        continuations_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.continuationStatus).toBe("available");
    const row = resp!.continuations[0];
    expect(row.model_policy_status).toBe("known");
    expect(row.requested_model).toBe("glm/glm-5.3");
    expect(row.actual_model).toBe("unknown");
    expect(row.actual_model_source).toBe("unknown");
    expect(row.original_task!.goal_id).toBe("GOAL-9");
    expect(row.receipts!.settlement_status).toBe("known");
    expect(row.budget!.output_budget).toBe("not_provided_by_handoff_facts");
    expect(row.recovery!.reapply_available).toBe(true);
    expect(row.recovery!.reapply_endpoint).toBe(CONTINUATION_RECHECK_ENDPOINT);
    expect(row.recovery!.claim.issued).toBe(false);
    expect(row.jump_targets!.goal.available).toBe(true);
    expect(row.jump_targets!.goal.target).toBe("/api/v1/task-center/goals/GOAL-9");
  });

  it("recovery 布尔只有后端显式 true 才为 true（字符串/缺失一律 false，fail-closed）", () => {
    const row = normalizeContinuationRow(
      b6Row({
        recovery: {
          state: "handoff_pending",
          final_hold: true,
          reason_code: "x",
          recovery_condition: "",
          terminal_at: 0,
          run_error: "",
          attached: "yes",
          attached_continuation_seq: "unknown",
          claim: { issued: "true", claim_id: "", revoked: false, consumed: false },
          cancel_available: "true",
          reapply_available: 1,
          reapply_endpoint: "/api/v1/chat/queue/continuation/recheck",
          reapply_request_count: 0,
        },
      })
    );
    expect(row!.recovery!.cancel_available).toBe(false);
    expect(row!.recovery!.reapply_available).toBe(false);
    expect(row!.recovery!.claim.issued).toBe(false);
    expect(row!.recovery!.attached).toBe("unknown");
  });

  it("jump_targets.available 非布尔即 unknown（不放假链接）", () => {
    const row = normalizeContinuationRow(
      b6Row({
        jump_targets: {
          session: { available: "yes", target: "/api/v1/sessions/s1/messages", reason: "" },
          goal: { available: true, target: "", reason: "goal_id_unknown" },
        },
      })
    );
    expect(row!.jump_targets!.session.available).toBe("unknown");
    expect(row!.jump_targets!.goal.available).toBe(true);
    expect(row!.jump_targets!.goal.reason).toBe("goal_id_unknown");
  });

  it("B6 过载行透传观测态事实；旧响应（无观测键）标为未提供", () => {
    const row = normalizeHandoffRow(b6HandoffRow());
    expect(row!.observation_facts_present).toBe(true);
    expect(row!.observation_only).toBe(true);
    expect(row!.dispatchable).toBe(false);
    expect(row!.bound_handoff_seq).toBe(77);
    expect(row!.unified_continuation).toBe("run.yield_handoff");
    const legacy = normalizeHandoffRow({ queue_id: "qh-old", session_id: "s1" });
    expect(legacy!.observation_facts_present).toBe(false);
    expect(legacy!.observation_only).toBe(false);
  });
});

describe("V12-D2-03 重新申请：真实幂等入口", () => {
  it("reapply_available=true 时渲染按钮并 POST 真实端点（body 含幂等键 handoff_id）", async () => {
    const calls: Array<{ url: string; body: Record<string, unknown> }> = [];
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        calls.push({ url, body: JSON.parse(String(init.body)) });
        return jsonResponse(
          {
            ok: true,
            accepted: true,
            queue_id: "qc-b6",
            handoff_id: "yc-b6",
            already_requested: false,
            state: "handoff_pending",
            hold_reason: "yield_continuation_recheck_requested",
            recheck_at: 3000,
            item: { queue_id: "qc-b6", status: "handoff_pending" },
          },
          202
        );
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-continuation-reapply");
    expect(btn).toBeInTheDocument();
    fireEvent.click(btn);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].url).toBe("/api/v1/chat/queue/continuation/recheck");
    expect(calls[0].body).toEqual({ session_id: "s1", queue_id: "qc-b6", handoff_id: "yc-b6" });
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("已受理")
    );
    expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("权威状态 handoff_pending");
    expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent(
      "yield_continuation_recheck_requested"
    );
  });

  it("重复点击只发一次请求（在途闸，不产生重复副作用）", async () => {
    let posts = 0;
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        posts += 1;
        return jsonResponse({ ok: true, accepted: true, state: "handoff_pending" }, 202);
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-continuation-reapply");
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("chat-queue-feedback")).toBeInTheDocument());
    expect(posts).toBe(1);
  });

  it("already_requested=true 显示幂等回执（不重复结算）", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        return jsonResponse(
          { ok: true, accepted: true, already_requested: true, state: "handoff_pending" },
          202
        );
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("重复请求幂等")
    );
  });

  it("409 显示权威状态/原因码/detail，不假装受理", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        return jsonResponse(
          {
            error: "continuation_recheck_conflict",
            reason_code: "yield_continuation_recheck_not_eligible",
            queue_id: "qc-b6",
            state: "claimed",
            detail: "接续项当前状态不可重新申请（仅终态 HOLD 可重判）",
          },
          409
        );
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    const feedback = await screen.findByTestId("chat-queue-feedback");
    expect(feedback).toHaveTextContent("409");
    expect(feedback).toHaveTextContent("权威状态 claimed");
    expect(feedback).toHaveTextContent("yield_continuation_recheck_not_eligible");
    expect(feedback).not.toHaveTextContent("已受理");
  });

  it("503（账本不可读/持久化不确定）如实显示未受理、未改变任何状态", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        return jsonResponse(
          { error: "continuation_recheck_unavailable", detail: "账本暂不可读；未受理、未改变任何状态" },
          503
        );
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    const feedback = await screen.findByTestId("chat-queue-feedback");
    expect(feedback).toHaveTextContent("503");
    expect(feedback).toHaveTextContent("未受理、未改变任何状态");
  });

  it("404 如实显示后端未找到该接续项", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        return jsonResponse({ error: "continuation_not_found", detail: "该会话下没有此接续项" }, 404);
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    expect(await screen.findByTestId("chat-queue-feedback")).toHaveTextContent("404");
  });

  it("网络失败显示未送达、状态未知（不宣称已受理）", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        throw new Error("network down");
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    const feedback = await screen.findByTestId("chat-queue-feedback");
    expect(feedback).toHaveTextContent("未送达");
    expect(feedback).toHaveTextContent("状态未知");
  });

  it("401 鉴权失败不显示已受理，并进入重新登录态", async () => {
    installFetch((url, init) => {
      if (url.endsWith(CONTINUATION_RECHECK_ENDPOINT) && init?.method === "POST") {
        return jsonResponse({ detail: "需要登录" }, 401);
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-reapply"));
    const feedback = await screen.findByTestId("chat-queue-feedback");
    expect(feedback).toHaveTextContent("鉴权未通过（401）");
    expect(feedback).not.toHaveTextContent("已受理");
  });

  it("reapply_available=false 不渲染按钮，只显示后端判定原因", () => {
    installFetch(() => undefined);
    setContinuations([
      b6Row({
        recovery: {
          ...(b6Row().recovery as Record<string, unknown>),
          reapply_available: false,
        },
      }),
    ]);
    render(<ChatQueue />);
    expect(screen.queryByTestId("chat-queue-continuation-reapply")).toBeNull();
    expect(screen.getByTestId("chat-queue-continuation-continue-note")).toHaveTextContent(
      "不可重新申请"
    );
  });

  it("后端声明入口与已核验端点不一致时不渲染按钮、不发送请求", () => {
    const fetchMock = installFetch(() => undefined);
    setContinuations([
      b6Row({
        recovery: {
          ...(b6Row().recovery as Record<string, unknown>),
          reapply_endpoint: "/api/v1/chat/queue/continuation/other",
        },
      }),
    ]);
    render(<ChatQueue />);
    expect(screen.queryByTestId("chat-queue-continuation-reapply")).toBeNull();
    expect(screen.getByTestId("chat-queue-continuation-continue-note")).toHaveTextContent("不一致");
    expect(
      fetchMock.mock.calls.filter(([u]) => String(u).includes("continuation/"))
    ).toHaveLength(0);
  });

  it("缺权威 handoff_id（幂等键）不渲染按钮", () => {
    installFetch(() => undefined);
    setContinuations([b6Row({ handoff_id: "" })]);
    render(<ChatQueue />);
    expect(screen.queryByTestId("chat-queue-continuation-reapply")).toBeNull();
    expect(screen.getByTestId("chat-queue-continuation-continue-note")).toHaveTextContent("handoff_id");
  });

  it("旧响应（无 recovery 块）不渲染重新申请按钮", () => {
    installFetch(() => undefined);
    const legacy = b6Row();
    delete legacy.recovery;
    delete legacy.jump_targets;
    delete legacy.model_policy;
    delete legacy.model_policy_status;
    delete legacy.actual_model;
    delete legacy.actual_model_source;
    delete legacy.requested_model;
    delete legacy.original_task;
    delete legacy.receipts;
    delete legacy.budget;
    setContinuations([legacy]);
    render(<ChatQueue />);
    expect(screen.queryByTestId("chat-queue-continuation-reapply")).toBeNull();
    expect(screen.getByTestId("chat-queue-continuation-continue-note")).toHaveTextContent("接续入口");
    expect(screen.getByTestId("chat-queue-continuation-model")).toHaveTextContent("未提供模型事实");
  });

  it("recheckContinuation 缺权威标识时不发请求（不发送注定非法的请求）", async () => {
    const fetchMock = installFetch(() => undefined);
    const result = await recheckContinuation("s1", "qc-b6", "");
    expect(result.status).toBe(0);
    expect(result.accepted).toBe(false);
    expect(result.error).toBe("invalid_request");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("2xx 但后端未显式 accepted=true 一律不算受理", async () => {
    installFetch(() => jsonResponse({ ok: true, state: "handoff_pending" }, 200));
    const result = await recheckContinuation("s1", "qc-b6", "yc-b6");
    expect(result.status).toBe(200);
    expect(result.ok).toBe(true);
    expect(result.accepted).toBe(false);
  });
});

describe("V12-D2-03 取消闸按后端授权", () => {
  it("B6 recovery.cancel_available=false 时禁用取消（即使状态为 handoff_pending）", () => {
    installFetch(() => undefined);
    setContinuations([
      b6Row({
        recovery: {
          ...(b6Row().recovery as Record<string, unknown>),
          cancel_available: false,
          reapply_available: false,
        },
      }),
    ]);
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-continuation-cancel") as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
  });

  it("B6 recovery.cancel_available=true 时可取消并走既有授权 DELETE", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        calls.push({ url, body: JSON.parse(String(init.body)) });
        return jsonResponse({ ok: true, item: { queue_id: "qc-b6", status: "cancelled" } });
      }
      return undefined;
    });
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-cancel"));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ session_id: "s1", queue_id: "qc-b6" });
  });
});

describe("V12-D2-03 展示：不冒充、不伪造", () => {
  it("接续行模型：请求模型与实际模型分列；actual_model=unknown 时不以请求模型冒充", () => {
    installFetch(() => undefined);
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    const line = screen.getByTestId("chat-queue-continuation-model");
    expect(line).toHaveTextContent("请求模型：glm/glm-5.3");
    expect(line).toHaveTextContent("实际模型：未提供");
    expect(line).not.toHaveTextContent("实际模型：glm/glm-5.3（");
  });

  it("有权威实际模型时显示模型与来源（continuation_event / run_end）", () => {
    installFetch(() => undefined);
    setContinuations([
      b6Row({ actual_model: "glm/glm-5.3-actual", actual_model_source: "run_end" }),
    ]);
    render(<ChatQueue />);
    const line = screen.getByTestId("chat-queue-continuation-model");
    expect(line).toHaveTextContent("实际模型：glm/glm-5.3-actual（来源 run_end）");
  });

  it("原任务/回执/预算有效值/恢复终态如实展示，输出预算缺失不虚构", () => {
    installFetch(() => undefined);
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-continuation-original-task")).toHaveTextContent("GOAL-9");
    expect(screen.getByTestId("chat-queue-continuation-original-task")).toHaveTextContent("进度证据字段 1 项");
    const receipts = screen.getByTestId("chat-queue-continuation-receipts");
    expect(receipts).toHaveTextContent("结算状态 known");
    expect(receipts).toHaveTextContent("截断 scope final_answer");
    const budget = screen.getByTestId("chat-queue-continuation-budget-detail");
    expect(budget).toHaveTextContent("接续有效轮次预算 40");
    expect(budget).toHaveTextContent("允许刷新预算 false");
    expect(budget).toHaveTextContent("单次输出预算 未提供（交接事实未携带）");
    const recovery = screen.getByTestId("chat-queue-continuation-recovery");
    expect(recovery).toHaveTextContent("终态 HOLD");
    expect(recovery).toHaveTextContent("凭据 未签发");
  });

  it("jump_targets 事实区只展示权威目标与可用性（无链接/按钮）；目标跳转按钮只在已核验入口一致时渲染", () => {
    installFetch(() => undefined);
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    const jump = screen.getByTestId("chat-queue-continuation-jump");
    expect(jump).toHaveTextContent("/api/v1/task-center/goals/GOAL-9");
    expect(jump).toHaveTextContent("已在当前会话");
    expect(jump).toHaveTextContent("目标详情跳转已接线");
    expect(jump.querySelector("a")).toBeNull();
    expect(jump.querySelector("button")).toBeNull();
    // V12-D2-04（UI-01）：真实按钮在操作区，且不是链接。
    const goalJump = screen.getByTestId("chat-queue-continuation-jump-goal");
    expect(goalJump.tagName).toBe("BUTTON");
  });

  it("jump_targets 未核验（unknown）时如实标注，不放假链接、不渲染跳转按钮", () => {
    installFetch(() => undefined);
    setContinuations([
      b6Row({
        jump_targets: {
          session: { available: "unknown", target: "/api/v1/sessions/s1/messages", reason: "session_existence_unverified" },
          goal: { available: false, target: "", reason: "goal_id_unknown" },
        },
      }),
    ]);
    render(<ChatQueue />);
    const jump = screen.getByTestId("chat-queue-continuation-jump");
    expect(jump).toHaveTextContent("未核验（unknown）");
    expect(jump).toHaveTextContent("session_existence_unverified");
    expect(jump).toHaveTextContent("不可用");
    expect(jump).toHaveTextContent("goal_id_unknown");
    expect(jump).toHaveTextContent("目标详情跳转未提供");
    expect(screen.queryByTestId("chat-queue-continuation-jump-goal")).toBeNull();
  });

  it("过载行显示观测态：仅观测/不可派发/绑定交接序号，且不提供重新申请入口", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [b6HandoffRow()] as never,
      overloadHandoffsStatus: "available",
      overloadHandoffsCount: 1,
    });
    render(<ChatQueue />);
    const line = screen.getByTestId("chat-queue-handoff-observation");
    expect(line).toHaveTextContent("仅观测");
    expect(line).toHaveTextContent("可派发 否");
    expect(line).toHaveTextContent("绑定交接序号 77");
    expect(line).toHaveTextContent("run.yield_handoff");
    expect(screen.getByTestId("chat-queue-handoff-continue-note")).toHaveTextContent("接续入口");
    expect(screen.queryByTestId("chat-queue-continuation-reapply")).toBeNull();
  });

  it("UI-13：不提供任何预算调整/保存/恢复默认控件（无权威写入口即不伪造）", () => {
    installFetch(() => undefined);
    setContinuations([b6Row()]);
    render(<ChatQueue />);
    expect(screen.queryByRole("button", { name: /预算|保存|恢复默认|调整/ })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});
