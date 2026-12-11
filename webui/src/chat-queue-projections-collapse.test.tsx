// V13-UX（Owner 指令 2026-12-11 12:46）：接续与等待恢复三区折叠状态栏回归。
// 原语义保留：三区渲染闸/空态/失败/legacy/不一致/取消/重申/跳转入口全部不变（v12-d2-01/02/03/04/30 锁定）；
// 新增契约：默认折叠为一行摘要；三源 available+计数一致+全 0 → 仅「无待恢复任务」；
// 非 0 显示真实分类数量与恢复中（next_recovery_at>0 = 后端已排程自动恢复）；
// 需人工处置（无自动恢复时间）/过期观察/读取失败/旧响应/计数不一致显式提示；
// unknown（权威未知）绝不伪装 0；展开/折叠 aria-expanded+aria-controls；普通队列互不影响；
// 折叠只影响展示，不影响轮询/后台接续语义。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { conversationStore } from "./core/conversation";
import type { HandoffProjectionStatus } from "./core/chat";
import { sessionStore } from "./core/stores";
import type { QueueItem } from "./core/types";

const RECHECK_ENDPOINT = "/api/v1/chat/queue/continuation/recheck";

function queueItem(over: Partial<QueueItem> = {}): QueueItem {
  return {
    queue_id: "q1",
    session_id: "s1",
    message: "排队正文",
    attachments: [],
    attachment_facts: [],
    model: "glm/glm-5.3",
    reasoning_effort: null,
    reasoning_mode: "auto",
    status: "queued",
    created_at: 1,
    ...over,
  };
}

function handoffRow(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    handoff_id: "h1",
    queue_id: "qh1",
    session_id: "s1",
    state: "handoff_pending",
    reason_code: "overload_handoff_waiting",
    recovery_condition: "",
    chain_id: "c1",
    attempt: 1,
    start_attempts: 0,
    recorded_at: 1000,
    next_at: 1060,
    recheck_at: 0,
    next_recovery_at: 1060,
    wait_remaining_s: 55,
    promoted_at: 0,
    claimed_at: 0,
    terminal_at: 0,
    run_generation: "gen-1",
    original_operation: { queue_id: "q0", origin: "human", origin_operation_id: "op-1" },
    previous_queue_id: "q0",
    goal_id: "GOAL-1",
    task_id: "TASK-1",
    goal_task_source: "managed_wait",
    budget: { status: "known" },
    budget_status: "known",
    task_budget_status: "known",
    rounds: { status: "known", rounds_used: 12, max_iterations: null, source: "historical_default" },
    permission: {},
    permission_status: "known",
    ingress: {},
    authorization_kind: "none",
    last_settlement: {},
    unsettled: [],
    model: "glm/glm-5.3",
    model_source: "overload.exhausted:request.model",
    session_model_override: null,
    override_strict: false,
    fallback_receipt: { from: "glm/glm-5.3", to: "glm/glm-5.3-fallback", reason: "overloaded" },
    status_code: 529,
    provider_code: "overloaded",
    abort_reason: "exhausted",
    fact_source: "engine:overload.exhausted",
    fact_schema: "overload.exhausted/v1",
    fact_seq: 42,
    provider_attempts: 3,
    overload_retries_used: 2,
    overload_retry_max: 2,
    attempt_cap: "unknown",
    retry_after_s: 60,
    retry_after_status: "present",
    retry_after_usable: true,
    retry_after_malformed: false,
    wait_s: 8,
    unfinished_round: null,
    rounds_used: 12,
    not_recoverable_reasons: [],
    observation_baseline_seq: 40,
    run_end: {},
    diagnostics: {},
    result_state: {
      last_receipt: {},
      unsettled: [],
      pending_receipt_recovery: [],
      run_end: {},
      settled_count: 4,
      tool_receipts_status: "known",
    },
    unknown_fields: ["attempt_cap"],
    ...over,
  };
}

function continuationRow(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    handoff_id: "yc1",
    queue_id: "qc1",
    session_id: "s1",
    kind: "run.yield_handoff",
    state: "handoff_pending",
    reason_code: "yield_continuation_waiting",
    recovery_condition: "等待到期判据（正常等待，不是失败）。",
    final_hold: false,
    handoff_seq: 77,
    origin_run_generation: "gen-9",
    ingress_channel: "web",
    reason_codes: ["round_budget_exhausted"],
    rounds_completed: 40,
    remaining_budget: 5,
    round_budget: { status: "known", max_iterations: 45 },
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
    next_at: 2060,
    recheck_at: 0,
    next_recovery_at: 2060,
    wait_remaining_s: 55,
    promoted_at: 0,
    claimed_at: 0,
    claimed_by: "",
    terminal_at: 0,
    start_attempts: 0,
    cancelled_by: "",
    payload_sha256: "abcdef0123456789abcdef",
    result_state: {
      last_receipt: {},
      unsettled: [],
      pending_receipt_recovery: [],
      settled_refs: ["r1", "r2"],
      stream_last_seq: 120,
      run_error: "",
    },
    unknown_fields: [],
    ...over,
  };
}

function observationRow(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    queue_id: "qo1",
    session_id: "s1",
    state: "expired",
    reason_code: "overload_direct_observation_expired",
    recovery_condition: "",
    baseline_seq: 40,
    recorded_at: 3000,
    terminal_at: 3100,
    model: "glm/glm-5.3",
    unknown_fields: [],
    ...over,
  };
}

function setProjections(opts: {
  handoffs?: unknown[];
  handoffStatus?: HandoffProjectionStatus;
  handoffCount?: number;
  continuations?: unknown[];
  continuationStatus?: HandoffProjectionStatus;
  continuationCount?: number;
  observations?: unknown[];
  observationStatus?: HandoffProjectionStatus;
  observationCount?: number;
}) {
  const handoffs = opts.handoffs ?? [];
  const continuations = opts.continuations ?? [];
  const observations = opts.observations ?? [];
  conversationStore.setState({
    queueItems: [],
    overloadHandoffs: handoffs as never,
    overloadHandoffsStatus: opts.handoffStatus ?? "available",
    overloadHandoffsCount: opts.handoffCount ?? handoffs.length,
    continuations: continuations as never,
    continuationsStatus: opts.continuationStatus ?? "available",
    continuationsCount: opts.continuationCount ?? continuations.length,
    expiredObservations: observations as never,
    observationsStatus: opts.observationStatus ?? "available",
    expiredObservationsCount: opts.observationCount ?? observations.length,
  });
}

beforeEach(() => {
  localStorage.clear();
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
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("V13-UX 接续与等待恢复折叠状态栏", () => {
  it("三源 available 且计数一致且全 0：摘要仅「无待恢复任务」，默认折叠", () => {
    setProjections({});
    render(<ChatQueue />);
    const toggle = screen.getByTestId("chat-queue-projections-toggle");
    expect(screen.getByTestId("chat-queue-projections-summary")).toHaveTextContent("无待恢复任务");
    expect(toggle).toHaveAttribute("aria-label", "接续与恢复");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls", "chat-queue-projections-body");
    expect(screen.getByTestId("chat-queue-projections-body")).toHaveAttribute("hidden");
  });

  it("有交接项：摘要显示分类数量与恢复中；点击展开详情/刷新/取消按钮可达", () => {
    setProjections({ handoffs: [handoffRow()] });
    render(<ChatQueue />);
    const summary = screen.getByTestId("chat-queue-projections-summary");
    expect(summary).toHaveTextContent("交接 1");
    expect(summary).toHaveTextContent("恢复中 1");
    expect(summary).not.toHaveTextContent("无待恢复任务");
    const toggle = screen.getByTestId("chat-queue-projections-toggle");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("chat-queue-projections-body")).not.toHaveAttribute("hidden");
    expect(screen.getByTestId("chat-queue-handoff-row")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-handoff-refresh")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-handoff-cancel")).toBeInTheDocument();
  });

  it("接续恢复中 + 终态 HOLD：摘要含恢复中与需人工处置显式提示", () => {
    setProjections({
      continuations: [
        continuationRow(),
        continuationRow({
          queue_id: "qc2",
          handoff_id: "yc2",
          final_hold: true,
          next_recovery_at: 0,
          wait_remaining_s: 0,
        }),
      ],
    });
    render(<ChatQueue />);
    const summary = screen.getByTestId("chat-queue-projections-summary");
    expect(summary).toHaveTextContent("接续 2");
    expect(summary).toHaveTextContent("恢复中 1");
    expect(summary).toHaveTextContent("需人工处置 1");
  });

  it("过期观察项显式提示：摘要含「过期观察」计数", () => {
    setProjections({ observations: [observationRow()] });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-projections-summary")).toHaveTextContent("过期观察 1");
  });

  it("读取失败/旧响应/计数不一致在摘要显式提示", () => {
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [],
      overloadHandoffsStatus: "unavailable",
      overloadHandoffsCount: 0,
      continuations: [],
      continuationsStatus: "legacy",
      continuationsCount: 0,
      expiredObservations: [],
      observationsStatus: "available",
      expiredObservationsCount: 2,
    });
    render(<ChatQueue />);
    const summary = screen.getByTestId("chat-queue-projections-summary");
    expect(summary).toHaveTextContent("交接读取失败");
    expect(summary).toHaveTextContent("接续旧响应");
    expect(summary).toHaveTextContent("观察计数不一致（后端 2/展示 0）");
  });

  it("unknown 源绝不伪装 0：摘要含未核验标注，展开后显式说明", () => {
    setProjections({
      handoffs: [],
      handoffStatus: "unknown",
      continuations: [continuationRow()],
      continuationStatus: "available",
      observations: [],
      observationStatus: "unknown",
    });
    render(<ChatQueue />);
    const summary = screen.getByTestId("chat-queue-projections-summary");
    expect(summary).toHaveTextContent("接续 1");
    expect(summary).toHaveTextContent("交接未核验");
    expect(summary).toHaveTextContent("观察未核验");
    expect(summary).not.toHaveTextContent("无待恢复任务");
    fireEvent.click(screen.getByTestId("chat-queue-projections-toggle"));
    expect(screen.getByTestId("chat-queue-projections-unverified")).toHaveTextContent("过载让出");
    expect(screen.getByTestId("chat-queue-projections-unverified")).toHaveTextContent("过期观察");
  });

  it("再次点击折叠：aria-expanded=false，详情重新隐藏", () => {
    setProjections({ handoffs: [handoffRow()] });
    render(<ChatQueue />);
    const toggle = screen.getByTestId("chat-queue-projections-toggle");
    fireEvent.click(toggle);
    expect(screen.getByTestId("chat-queue-projections-body")).not.toHaveAttribute("hidden");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("chat-queue-projections-body")).toHaveAttribute("hidden");
  });

  it("展开后重新申请与跳转入口可达（原闸语义保留）", () => {
    setProjections({
      continuations: [
        continuationRow({
          state: "handoff_pending",
          recovery: {
            state: "handoff_pending",
            final_hold: true,
            cancel_available: true,
            reapply_available: true,
            reapply_endpoint: RECHECK_ENDPOINT,
            reapply_request_count: 0,
            claim: { issued: false, claim_id: "", revoked: false, consumed: false },
          },
          jump_targets: {
            session: { available: true, target: "/api/v1/sessions/s1/messages", reason: "" },
            goal: { available: true, target: "/api/v1/task-center/goals/GOAL-9", reason: "" },
          },
        }),
      ],
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-projections-toggle"));
    expect(screen.getByTestId("chat-queue-continuation-reapply")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-continuation-jump-goal")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-continuation-cancel")).toBeInTheDocument();
  });

  it("普通队列与折叠状态栏互不影响", () => {
    setProjections({});
    conversationStore.setState({ queueItems: [queueItem()] });
    render(<ChatQueue />);
    const queueToggle = screen.getByTestId("chat-queue-toggle");
    const projToggle = screen.getByTestId("chat-queue-projections-toggle");
    expect(screen.getByTestId("chat-queue-list")).toBeInTheDocument();
    fireEvent.click(projToggle);
    expect(screen.getByTestId("chat-queue-list")).toBeInTheDocument();
    fireEvent.click(queueToggle);
    expect(screen.queryByTestId("chat-queue-list")).toBeNull();
    expect(screen.getByTestId("chat-queue-projections-body")).not.toHaveAttribute("hidden");
  });
});
