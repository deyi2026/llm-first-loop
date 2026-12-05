// V12-D2-02（独立前端 Lane，UI-13/UI-14/UI-15 接续与过期观察项子用例）。
// 契约来源（只读核验，B 未提交工作树 + D7 回执 §4）：
//   GET /api/v1/chat/queue 新增 continuations/continuations_count/continuations_available
//   与 expired_observations/expired_observations_count/expired_observations_available
//   （src/llm_loop/web/routes.py:2416-2476）
//   接续行：src/llm_loop/web/yield_continuation.py:689-761（continuation_view）
//   过期观察行：routes.py:2426-2456（origin=overload_direct_observation + status=expired）
//   取消闸：human_turn_queue.py:899-919 只允许 queued|handoff_pending；expired → 409
//   接续投影不含模型事实 ⇒ 不以请求模型冒充实际模型
//   实际模型契约：fallback.py:394-398 fallback_receipt={from,to,reason}；run.end model_used
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { conversationStore } from "./core/conversation";
import { actualModelOfOverloadRow, fetchQueueList, normalizeHandoffRow } from "./core/chat";
import { sessionStore } from "./core/stores";

/** B 侧 continuation_view 的真实行形状（字段名/类型逐项对齐）。 */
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

/** routes.py:2440-2452 过期观察项真实行形状（无实际模型事实）。 */
function observationRow(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    queue_id: "qo1",
    session_id: "s1",
    state: "expired",
    reason_code: "observation_ttl_expired",
    recovery_condition: "",
    baseline_seq: 30,
    recorded_at: 1500,
    terminal_at: 1900,
    model: "glm/glm-5.3",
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

describe("V12-D2-02 接续/过期观察投影：读取契约", () => {
  it("透传 continuations 与 expired_observations（available=true）并保留 unknown 字面量", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        continuations: [continuationRow({ rounds_completed: "unknown" })],
        continuations_count: 1,
        continuations_available: true,
        expired_observations: [observationRow()],
        expired_observations_count: 1,
        expired_observations_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp).not.toBeNull();
    expect(resp!.continuationStatus).toBe("available");
    expect(resp!.continuations).toHaveLength(1);
    expect(resp!.continuationCount).toBe(1);
    const row = resp!.continuations[0];
    expect(row.queue_id).toBe("qc1");
    expect(row.kind).toBe("run.yield_handoff");
    expect(row.final_hold).toBe(false);
    expect(row.rounds_completed).toBe("unknown");
    expect(row.remaining_budget).toBe(5);
    expect(row.result_state.settled_refs).toEqual(["r1", "r2"]);
    expect(row.task_budget.numeric_status).toBe("known");
    expect(resp!.observationStatus).toBe("available");
    expect(resp!.expiredObservations).toHaveLength(1);
    expect(resp!.expiredObservations[0].state).toBe("expired");
    expect(resp!.expiredObservations[0].model).toBe("glm/glm-5.3");
  });

  it("旧响应（无 continuations_available / expired_observations_available 键）标 legacy，不产生假空", async () => {
    installFetch(() => jsonResponse({ items: [], count: 0, queued: 0, claimed: 0 }));
    const resp = await fetchQueueList("s1");
    expect(resp!.continuationStatus).toBe("legacy");
    expect(resp!.continuations).toEqual([]);
    expect(resp!.observationStatus).toBe("legacy");
    expect(resp!.expiredObservations).toEqual([]);
  });

  it("continuations available=false + 空列表标 unavailable，与真实空列表区分", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        continuations: [],
        continuations_count: 0,
        continuations_available: false,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.continuationStatus).toBe("unavailable");
    expect(resp!.continuations).toEqual([]);
  });

  it("expired_observations available=true 但行不是数组时按不可用处理（fail-closed）", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        expired_observations: null,
        expired_observations_count: 0,
        expired_observations_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.observationStatus).toBe("unavailable");
  });

  it("缺 queue_id/session_id 的行被丢弃（不展示半真事实），并保留计数不一致提示所需计数", async () => {
    installFetch(() =>
      jsonResponse({
        items: [],
        count: 0,
        queued: 0,
        claimed: 0,
        continuations: [continuationRow({ queue_id: "" })],
        continuations_count: 1,
        continuations_available: true,
      })
    );
    const resp = await fetchQueueList("s1");
    expect(resp!.continuationStatus).toBe("available");
    expect(resp!.continuations).toEqual([]);
    expect(resp!.continuationCount).toBe(1);
  });
});

describe("V12-D2-02 实际模型取值（不把请求模型当实际模型）", () => {
  it("有替补回执时实际模型取 fallback_receipt.to", () => {
    const row = normalizeHandoffRow({
      queue_id: "qh1",
      session_id: "s1",
      model: "glm/glm-5.3",
      model_source: "overload.exhausted:request.model",
      fallback_receipt: { from: "glm/glm-5.3", to: "glm/glm-5.3-fallback", reason: "overloaded" },
      run_end: {},
      result_state: {},
    });
    expect(row).not.toBeNull();
    expect(actualModelOfOverloadRow(row!)).toEqual({
      model: "glm/glm-5.3-fallback",
      source: "替补回执 fallback_receipt.to",
    });
  });

  it("无替补回执时取 run 终态 model_used", () => {
    const row = normalizeHandoffRow({
      queue_id: "qh1",
      session_id: "s1",
      model: "glm/glm-5.3",
      fallback_receipt: null,
      run_end: { model_used: "glm/glm-5.3-actual" },
      result_state: {},
    });
    expect(actualModelOfOverloadRow(row!)).toEqual({
      model: "glm/glm-5.3-actual",
      source: "run 终态 model_used",
    });
  });

  it("两者都缺即 null（不以请求模型冒充实际模型）", () => {
    const row = normalizeHandoffRow({
      queue_id: "qh1",
      session_id: "s1",
      model: "glm/glm-5.3",
      fallback_receipt: null,
      run_end: {},
      result_state: {},
    });
    expect(actualModelOfOverloadRow(row!)).toBeNull();
  });
});

describe("V12-D2-02 接续与过期观察：ChatQueue 真实展示与操作", () => {
  it("只有接续项时 dock 必须渲染，并显示原因/恢复条件/预算数值事实/原任务/结果", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    const section = screen.getByTestId("chat-queue-continuations");
    expect(section).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-continuation-row")).toBeInTheDocument();
    expect(section).toHaveTextContent("yield_continuation_waiting");
    expect(section).toHaveTextContent("等待到期判据");
    expect(screen.getByTestId("chat-queue-continuation-next")).toHaveTextContent("下次恢复");
    expect(screen.getByTestId("chat-queue-continuation-budget")).toHaveTextContent("轮次预算 known");
    expect(screen.getByTestId("chat-queue-continuation-budget")).toHaveTextContent("数值 known");
    expect(screen.getByTestId("chat-queue-continuation-budget")).toHaveTextContent("剩余 120");
    expect(screen.getByTestId("chat-queue-continuation-refs")).toHaveTextContent("GOAL-9");
    expect(screen.getByTestId("chat-queue-continuation-refs")).toHaveTextContent("TASK-9");
    expect(screen.getByTestId("chat-queue-continuation-result")).toHaveTextContent("已结算引用 2");
    expect(screen.getByTestId("chat-queue-continuation-obligations")).toHaveTextContent("未结算 0");
  });

  it("终态 HOLD 接续项标注需人工处置，且 next_recovery_at=0 不显示 1970 时间", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [
        continuationRow({
          reason_code: "yield_continuation_round_budget_exhausted",
          recovery_condition: "原轮次预算扣除已用轮次后无余量；不得靠新 run 刷新，需人工处置。",
          final_hold: true,
          next_at: 0,
          recheck_at: 0,
          next_recovery_at: 0,
          wait_remaining_s: 0,
        }),
      ] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-continuation-reason")).toHaveTextContent("终态 HOLD");
    expect(screen.getByTestId("chat-queue-continuation-next")).toHaveTextContent("无自动恢复");
  });

  it("任务预算已撤销/停止相位如实显示", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [
        continuationRow({
          task_budget: {
            status: "known",
            phase: "revoked",
            stop_reason: "owner_revoked",
            numeric_status: "unknown",
            remaining: "unknown",
            outstanding_or_unknown: "unknown",
            over_limit_dimensions: [],
          },
        }),
      ] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    const budget = screen.getByTestId("chat-queue-continuation-budget");
    expect(budget).toHaveTextContent("已撤销/停止");
    expect(budget).toHaveTextContent("owner_revoked");
    expect(budget).toHaveTextContent("数值 unknown");
  });

  it("接续行不显示请求模型冒充实际模型（后端投影未提供模型事实）", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-continuation-model")).toHaveTextContent("未提供模型事实");
  });

  it("取消接续走真实 DELETE /api/v1/chat/queue（session_id+queue_id），成功后显示回执", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        calls.push({ url, body: JSON.parse(String(init.body)) });
        return jsonResponse({ ok: true, item: { queue_id: "qc1", status: "cancelled" } });
      }
      return undefined;
    });
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-cancel"));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ session_id: "s1", queue_id: "qc1" });
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("已取消接续项")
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
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByTestId("chat-queue-continuation-cancel"));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent(
        "排队项不存在或已在发送中，无法取消"
      )
    );
  });

  it("终态接续项（cancelled）禁用取消按钮并给出原因", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow({ state: "cancelled", cancelled_by: "user" })] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    const btn = screen.getByTestId("chat-queue-continuation-cancel") as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toMatch(/不可取消/);
    expect(screen.getByTestId("chat-queue-continuation-state")).toHaveTextContent("取消方 user");
  });

  it("过期观察项展示原因且不提供取消按钮（expired 终态后端 409）", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      expiredObservations: [observationRow()] as never,
      observationsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-observation-row")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-observation-reason")).toHaveTextContent("observation_ttl_expired");
    expect(screen.getByTestId("chat-queue-observation-reason")).toHaveTextContent("恢复条件：未提供");
    expect(screen.getByTestId("chat-queue-observation-model")).toHaveTextContent("实际模型：未提供");
    expect(screen.getByTestId("chat-queue-observation-terminal")).toHaveTextContent("不提供取消按钮");
    expect(screen.queryByTestId("chat-queue-observation-cancel")).toBeNull();
  });

  it("接续/观察投影不可用时显示不可用提示，不显示「无接续项」", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [],
      continuationsStatus: "unavailable",
      expiredObservations: [],
      observationsStatus: "unavailable",
    });
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-continuation-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-queue-continuation-empty")).toBeNull();
    expect(screen.getByTestId("chat-queue-observation-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-queue-observation-empty")).toBeNull();
  });

  it("只有接续项（无 items）时不新增 3s 轮询", () => {
    installFetch(() => undefined);
    const intervalSpy = vi.spyOn(window, "setInterval");
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    expect(intervalSpy.mock.calls.filter(([, ms]) => ms === 3000)).toHaveLength(0);
  });

  it("不提供「继续/重新申请」假按钮", () => {
    installFetch(() => undefined);
    conversationStore.setState({
      queueItems: [],
      continuations: [continuationRow()] as never,
      continuationsStatus: "available",
    });
    render(<ChatQueue />);
    expect(screen.queryByRole("button", { name: /继续/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /重新申请/ })).toBeNull();
    expect(screen.getByTestId("chat-queue-continuation-continue-note")).toHaveTextContent("接续入口");
  });
});
