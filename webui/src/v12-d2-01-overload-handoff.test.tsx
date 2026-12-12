// V12-D2-01（独立前端 Lane，UI-14/UI-15/UI-01 交接投影子用例）。
// 契约来源（只读核验，file:line 为 B lane-82888688 工作树）：
//   GET /api/v1/chat/queue 顶层 7 键：items/count/queued/claimed +
//   overload_handoffs/overload_handoffs_count/overload_handoffs_available
//   （src/llm_loop/web/routes.py:2376-2406）
//   行字段：src/llm_loop/web/overload_handoff.py:1366-1483；UNKNOWN 字面量 "unknown"（:176）
//   取消：DELETE /api/v1/chat/queue；cancel_with_item 允许 queued|handoff_pending
//   （src/llm_loop/web/human_turn_queue.py:886-905）；claimed → 409 queue_cancel_conflict
//   list_active 只返回 queued+claimed（:848-852）⇒ handoff_pending 不在 items
//   浏览器不可领取交接项：dispatch 对 origin=overload_handoff 仅 server-fallback 可领
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { conversationStore } from "./core/conversation";
import { fetchQueueList } from "./core/chat";
import { sessionStore } from "./core/stores";
import type { QueueItem } from "./core/types";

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

/** B 侧 overload_handoff_view 的真实行形状（字段名/类型逐项对齐）。 */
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
    // 真实契约：fallback.py:394-398 fallback_receipt={from,to,reason}（不是 model/provider）。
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
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("V12-D2-01 过载让出交接投影：读取契约", () => {
  it("透传后端交接投影（available=true）并保留 unknown 字面量，不改写为 0/空", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        overload_handoffs: [handoffRow()],
        overload_handoffs_count: 1,
        overload_handoffs_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp).not.toBeNull();
    expect(resp!.handoffStatus).toBe("available");
    expect(resp!.handoffs).toHaveLength(1);
    expect(resp!.handoffCount).toBe(1);
    const row = resp!.handoffs[0];
    expect(row.queue_id).toBe("qh1");
    expect(row.next_recovery_at).toBe(1060);
    expect(row.attempt_cap).toBe("unknown");
    expect(row.model).toBe("glm/glm-5.3");
    expect(row.fallback_receipt).toEqual({
      from: "glm/glm-5.3",
      to: "glm/glm-5.3-fallback",
      reason: "overloaded",
    });
    expect(row.result_state.settled_count).toBe(4);
    expect(row.unknown_fields).toEqual(["attempt_cap"]);
  });

  it("旧响应（无 overload_handoffs_available 键）标 legacy，不产生假空列表", async () => {
    installFetch(() => jsonResponse({ items: [], count: 0, queued: 0, claimed: 0 }));
    const resp = await fetchQueueList("s1");
    expect(resp).not.toBeNull();
    expect(resp!.handoffStatus).toBe("legacy");
    expect(resp!.handoffs).toEqual([]);
    expect(resp!.handoffCount).toBe(0);
  });

  it("投影失败（available=false + 空列表）标 unavailable，与真实空列表区分", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        overload_handoffs: [],
        overload_handoffs_count: 0,
        overload_handoffs_available: false,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.handoffStatus).toBe("unavailable");
    expect(resp!.handoffs).toEqual([]);
  });

  it("available=true 但行不是数组时按不可用处理（fail-closed，不显示假空）", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        overload_handoffs: null,
        overload_handoffs_count: 0,
        overload_handoffs_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.handoffStatus).toBe("unavailable");
  });
});

describe("V12-D2-01 过载让出交接投影：ChatQueue 真实展示与操作", () => {
  it("items 为空但存在交接项时 dock 必须渲染，并显示原因/次数/下次恢复/请求与实际模型/结果/原任务", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    const section = screen.getByTestId("chat-queue-handoffs");
    expect(section).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-handoff-row")).toBeInTheDocument();
    expect(section).toHaveTextContent("overload_handoff_waiting");
    expect(section).toHaveTextContent("链上接续 1");
    expect(section).toHaveTextContent("启动尝试 0");
    expect(screen.getByTestId("chat-queue-handoff-next")).toHaveTextContent("下次恢复");
    expect(screen.getByTestId("chat-queue-handoff-model")).toHaveTextContent("glm/glm-5.3");
    expect(screen.getByTestId("chat-queue-handoff-model")).toHaveTextContent("glm/glm-5.3-fallback");
    expect(screen.getByTestId("chat-queue-handoff-result")).toHaveTextContent("已结算 4");
    expect(screen.getByTestId("chat-queue-handoff-refs")).toHaveTextContent("GOAL-1");
    expect(screen.getByTestId("chat-queue-handoff-refs")).toHaveTextContent("TASK-1");
    expect(screen.getByTestId("chat-queue-handoff-unknown")).toHaveTextContent("attempt_cap");
  });

  it("next_recovery_at=0（终态 HOLD）显示无自动恢复时间，不显示 1970 时间", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [
        handoffRow({
          state: "handoff_pending",
          reason_code: "overload_handoff_attempts_exhausted",
          recovery_condition: "链上接续次数已用尽；需人工处置（不再自动重试）。",
          next_at: 0,
          recheck_at: 0,
          next_recovery_at: 0,
          wait_remaining_s: 0,
        }),
      ] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-handoff-next")).toHaveTextContent("无自动恢复");
    expect(screen.getByTestId("chat-queue-handoff-row")).toHaveTextContent("需人工处置");
  });

  it("投影不可用时显示不可用提示，不显示「无交接项」", () => {
    installFetch(() => undefined);
    conversationStore.setState({ queueItems: [], overloadHandoffs: [], overloadHandoffsStatus: "unavailable" });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-handoff-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-queue-handoff-empty")).toBeNull();
  });

  it("可用且真实为空时（dock 因排队项可见）显示「无交接项」", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [queueItem()],
      overloadHandoffs: [],
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-handoff-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-queue-handoff-unavailable")).toBeNull();
  });

  it("没有任何事实时不渲染 dock（不制造假空列表，也不把 unknown 当成空）", () => {
    installFetch(() => undefined);
    conversationStore.setState({ queueItems: [], overloadHandoffs: [], overloadHandoffsStatus: "available" });
    const { container } = render(<ChatQueue />);
    // V12-C57 披露契约（独审batch4 P1 修复）：available+真实空 → 不得整坞隐藏，须如实披露「无交接项」。
    expect(container.querySelector('[data-testid="chat-queue"]')).not.toBeNull();
    expect(screen.getByTestId("chat-queue-handoff-empty")).toBeInTheDocument();
    conversationStore.setState({ queueItems: [], overloadHandoffs: [], overloadHandoffsStatus: "unknown" });
    const second = render(<ChatQueue />);
    expect(second.container.querySelector('[data-testid="chat-queue"]')).toBeNull();
  });

  it("旧响应（legacy）在 dock 可见时如实说明后端未提供投影", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [queueItem()],
      overloadHandoffs: [],
      overloadHandoffsStatus: "legacy",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-handoff-legacy")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-queue-handoff-empty")).toBeNull();
  });

  it("取消交接走真实 DELETE /api/v1/chat/queue（session_id+queue_id），成功后显示回执", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        calls.push({ url, body: JSON.parse(String(init.body)) });
        return jsonResponse({ ok: true, item: queueItem({ queue_id: "qh1", status: "queued" }) });
      }
      return undefined;
    });
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-handoff-cancel"));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ session_id: "s1", queue_id: "qh1" });
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("已取消交接项")
    );
  });

  it("取消冲突（409）把后端 detail 原样显示，不假装成功", async () => {
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        return jsonResponse(
          { error: "queue_cancel_conflict", detail: "排队项不存在或已在发送中，无法取消" },
          409
        );
      }
      return undefined;
    });
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-handoff-cancel"));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent(
        "排队项不存在或已在发送中，无法取消"
      )
    );
  });

  it("不可取消的状态（claimed）禁用取消按钮并给出原因", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow({ state: "claimed" })] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-handoff-cancel") as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toMatch(/发送中|不可取消/);
  });

  it("不提供「继续/重新申请」假按钮，并说明后端接续入口尚未提供", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.queryByRole("button", { name: /继续/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /重新申请/ })).toBeNull();
    expect(screen.getByTestId("chat-queue-handoff-continue-note")).toHaveTextContent("接续入口");
  });

  it("重复点击取消只发一次请求（幂等：按钮在途禁用）", async () => {
    let deletes = 0;
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        deletes += 1;
        return jsonResponse({ ok: true, item: queueItem({ queue_id: "qh1" }) });
      }
      return undefined;
    });
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-handoff-cancel");
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(() => expect(deletes).toBeGreaterThanOrEqual(1));
    expect(deletes).toBe(1);
  });

  it("已提升的交接项（items 内 origin=overload_handoff）禁用编辑回填与立即插入，并标注来源", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [queueItem({ queue_id: "qh1", origin: "overload_handoff" } as Partial<QueueItem>)],
      streaming: true,
      backgroundRunning: true,
      activeRunGeneration: "gen-1",
      overloadHandoffs: [] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    // Owner 2026-12-12 03:08 P0：系统来源项移入「系统通知」聚合块——不提供编辑/
    // 立即插入按钮（而非仅禁用），只保留受管取消与来源简标（不展示长 JSON）。
    expect(screen.queryByTestId("chat-queue-edit")).toBeNull();
    expect(screen.queryByTestId("chat-queue-interject")).toBeNull();
    expect(screen.queryByTestId("chat-queue-list")).toBeNull(); // 人类消息列表为空
    const remove = screen.getByTestId("chat-queue-system-remove") as HTMLButtonElement;
    expect(remove.disabled).toBe(false);
    const status = screen.getByTestId("chat-queue-system-status");
    expect(status).toHaveTextContent("过载接续");
    expect(screen.getByTestId("chat-queue-system-notices")).toBeDefined();
  });

  it("只有交接项（无 items）时不新增 3s 轮询；存在 items 时保持既有 3s 轮询", () => {
    installFetch(() => undefined);
    const intervalSpy = vi.spyOn(window, "setInterval");
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    const first = render(<ChatQueue />);
    expect(intervalSpy.mock.calls.filter(([, ms]) => ms === 3000)).toHaveLength(0);
    first.unmount();
    conversationStore.setState({ queueItems: [queueItem()], overloadHandoffs: [] as never });
    render(<ChatQueue />);
    expect(intervalSpy.mock.calls.filter(([, ms]) => ms === 3000).length).toBeGreaterThan(0);
  });

  it("交接项区提供真实刷新按钮（复用既有 GET，不新建端点）", async () => {
    const fetchMock = installFetch((url) => {
      if (url.includes("/api/v1/chat/queue?")) {
        return jsonResponse({
          items: [],
          count: 0,
          queued: 0,
          claimed: 0,
          overload_handoffs: [handoffRow({ attempt: 2 })],
          overload_handoffs_count: 1,
          overload_handoffs_available: true,
        });
      }
      return undefined;
    });
    conversationStore.setState({
      queueItems: [],
      overloadHandoffs: [handoffRow()] as never,
      overloadHandoffsStatus: "available",
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-handoff-refresh"));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-handoff-row")).toHaveTextContent("链上接续 2")
    );
    const queueGets = fetchMock.mock.calls.filter(([u]) => String(u).includes("/api/v1/chat/queue?"));
    expect(queueGets.length).toBeGreaterThan(0);
  });
});
