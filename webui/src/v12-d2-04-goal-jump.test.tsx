// V12-D2-04（UI-01）：接续行「跳转目标」的真实接线——不允许把事实展示冒充可点击闭环。
// 契约来源（只读核验，非推测）：
//   - 任务中心既有鉴权详情入口 GET /api/v1/task-center/goals/{goal_id}
//     （web/task_center_routes.py:55；未知目标 404 goal_not_found；不可用 503 goal_detail_unavailable）
//   - 后端 jump_targets（B6 web/yield_continuation.py:1219-1234）：goal.available = goal_known
//     （只表示行内 goal_id 已知，不等于目标存在）；target 按原样插值 goal_id。
//   - 应用无路由：主区视图由 mainViewStore 切换；任务中心子视图与目标选中态为组件本地 state。
// 接线：ChatQueue 按钮（三重闸）→ mainViewStore.setView("tasks") + goalFocusStore.request(goal_id)
//      → TasksCenter 切到 goals 子视图 → GoalProgress 按 id 读取权威详情
//      （目标不在当前列表页时补一行并如实标注，不伪造列表事实）。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { GoalProgress } from "./components/tasks/GoalProgress";
import { TasksCenter } from "./components/tasks/TasksCenter";
import { conversationStore } from "./core/conversation";
import { goalFocusStore } from "./core/goalFocus";
import { normalizeContinuationRow } from "./core/chat";
import { mainViewStore, sessionStore } from "./core/stores";
import { clearAuthRequired } from "./core/authSession";

const h = vi.hoisted(() => {
  const listeners: Array<(value: Record<string, unknown> | null) => void> = [];
  return {
    push: (value: Record<string, unknown> | null) => {
      for (const listener of [...listeners]) listener(value);
    },
    subscribe: (listener: (value: Record<string, unknown> | null) => void) => {
      listeners.push(listener);
      return () => {
        const index = listeners.indexOf(listener);
        if (index >= 0) listeners.splice(index, 1);
      };
    },
  };
});

vi.mock("./core/coordinationBoard", () => ({
  subscribeCoordinationBoard: h.subscribe,
  fetchCoordinationBoard: () => Promise.resolve(null),
  refreshCoordinationBoard: () => Promise.resolve(),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function continuationRow(over: Record<string, unknown> = {}) {
  return normalizeContinuationRow({
    handoff_id: "yc-d4",
    queue_id: "qc-d4",
    session_id: "s1",
    kind: "run.yield_handoff",
    state: "handoff_pending",
    reason_code: "yield_continuation_round_budget_exhausted",
    final_hold: true,
    goal_id: "GOAL-9",
    task_id: "T-1",
    recovery: {
      state: "handoff_pending",
      final_hold: true,
      cancel_available: true,
      reapply_available: false,
      reapply_endpoint: "",
      reapply_request_count: 0,
      claim: { issued: false, claim_id: "", revoked: false, consumed: false },
    },
    jump_targets: {
      session: { available: true, target: "/api/v1/sessions/s1/messages", reason: "" },
      goal: { available: true, target: "/api/v1/task-center/goals/GOAL-9", reason: "" },
    },
    ...over,
  });
}

function setContinuations(rows: unknown[]) {
  conversationStore.setState({
    queueItems: [],
    continuations: rows as never,
    continuationsStatus: "available",
    continuationsCount: rows.length,
  });
}

function installFetch(action: (url: string) => Response | undefined) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const response = action(url);
    if (response) return response;
    if (url.includes("/api/v1/chat/queue?")) return jsonResponse({ items: [], count: 0, queued: 0, claimed: 0 });
    return jsonResponse({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const goalPage = (goals: Array<Record<string, unknown>>) => ({
  available: true,
  goals,
  visible_count: goals.length,
  has_more: false,
  window_truncated: false,
  degraded: [],
});

const goalDetail = (goalId: string) => ({
  goal_id: goalId,
  objective: "远端目标",
  status: "active",
  owner_session_id: "s1",
  task_data_available: true,
  task_count: 1,
  done_count: 0,
  open_count: 1,
  ready_count: 0,
  tasks: [{ task_id: "T-1", title: "任务一", status: "pending", frontier_state: "pending" }],
  degraded: [],
  last_checkpoint: { what: "检查点事实" },
});

beforeEach(() => {
  localStorage.clear();
  clearAuthRequired();
  goalFocusStore.reset();
  mainViewStore.setView("chat");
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

describe("V12-D2-04 UI-01：目标详情跳转真实接线", () => {
  it("按钮只在后端 available=true + goal_id 可用 + target 与已核验入口逐字一致时渲染；点击切主区并发起聚焦请求", () => {
    installFetch(() => undefined);
    setContinuations([continuationRow()]);
    render(<ChatQueue />);
    const facts = screen.getByTestId("chat-queue-continuation-jump");
    expect(facts.querySelector("a")).toBeNull();
    expect(facts.querySelector("button")).toBeNull();
    const button = screen.getByTestId("chat-queue-continuation-jump-goal");
    expect(button.tagName).toBe("BUTTON");
    const before = goalFocusStore.getState().seq;
    fireEvent.click(button);
    expect(mainViewStore.getState().view).toBe("tasks");
    expect(goalFocusStore.getState().goalId).toBe("GOAL-9");
    expect(goalFocusStore.getState().seq).toBe(before + 1);
  });

  it("available=false / unknown / target 不一致 / goal_id unknown → 不渲染任何跳转按钮", () => {
    installFetch(() => undefined);
    const session = { available: true, target: "/api/v1/sessions/s1/messages", reason: "" };
    const variants: Array<[string, Record<string, unknown>]> = [
      ["available=false", { jump_targets: { session, goal: { available: false, target: "", reason: "goal_id_unknown" } } }],
      ["available=unknown", { jump_targets: { session, goal: { available: "unknown", target: "", reason: "" } } }],
      ["target 不一致", { jump_targets: { session, goal: { available: true, target: "/api/v1/task-center/goals/OTHER", reason: "" } } }],
      ["goal_id unknown", { goal_id: "unknown" }],
    ];
    for (const [name, over] of variants) {
      setContinuations([continuationRow(over)]);
      const view = render(<ChatQueue />);
      expect(screen.queryByTestId("chat-queue-continuation-jump-goal"), name).toBeNull();
      expect(screen.getByTestId("chat-queue-continuation-jump")).toHaveTextContent("目标详情跳转未提供");
      view.unmount();
    }
  });

  it("GoalProgress：聚焦目标不在当前列表页 → 按 id 读取权威详情并如实标注", async () => {
    const fetchMock = installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) {
        return jsonResponse(goalPage([{ goal_id: "GOAL-IN", objective: "页内目标", status: "active", owner_session_id: "s1" }]));
      }
      if (url.endsWith("/api/v1/task-center/goals/GOAL-FAR")) return jsonResponse(goalDetail("GOAL-FAR"));
      return jsonResponse({}, 404);
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set(["s1"])} canAssist={() => false} onAssist={() => {}} />);
    await screen.findByTestId("goal-row");
    expect(screen.queryByTestId("goal-detail-by-id")).toBeNull();
    act(() => goalFocusStore.request("GOAL-FAR"));
    const byId = await screen.findByTestId("goal-detail-by-id");
    await waitFor(() => expect(byId).toHaveTextContent("检查点事实"));
    expect(byId).toHaveTextContent("任务一");
    const rows = screen.getAllByTestId("goal-row");
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent("不在当前列表页");
    const urls = fetchMock.mock.calls.map(([input]) => String(input));
    expect(urls).toContain("/api/v1/task-center/goals/GOAL-FAR");
  });

  it("GoalProgress：后端 404 → 如实显示未找到；401 → 请重新登录（不放假详情）", async () => {
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) return jsonResponse(goalPage([]));
      if (url.endsWith("/api/v1/task-center/goals/GOAL-404")) return jsonResponse({ detail: "goal_not_found" }, 404);
      if (url.endsWith("/api/v1/task-center/goals/GOAL-401")) return jsonResponse({ detail: "unauthorized" }, 401);
      return jsonResponse({}, 404);
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set()} canAssist={() => false} onAssist={() => {}} />);
    await screen.findByText("当前快照没有匹配目标");
    act(() => goalFocusStore.request("GOAL-404"));
    const byId = await screen.findByTestId("goal-detail-by-id");
    await waitFor(() => expect(byId).toHaveTextContent("后端未找到该目标（404 goal_not_found）"));
    act(() => goalFocusStore.request("GOAL-401"));
    await waitFor(() => expect(screen.getByTestId("goal-detail-by-id")).toHaveTextContent("请重新登录"));
    clearAuthRequired();
  });

  it("TasksCenter：收到聚焦请求切到 goals 子视图（复用既有入口，不新增轮询）", async () => {
    const fetchMock = installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) return jsonResponse(goalPage([]));
      return jsonResponse({});
    });
    render(<TasksCenter />);
    await screen.findByTestId("tasks-center");
    act(() => {
      h.push({
        generated_at: "2026-12-04T23:00:00+08:00",
        degraded: [],
        overlaps: [],
        deployment: { in_sync: true },
        lanes: [],
        channel: { active_lanes: 0, pending_help: 0, blocking_help: 0, merging_pending: 0, sessions: [], help_items: [] },
      });
    });
    expect(screen.queryByTestId("tasks-goals")).toBeNull();
    act(() => goalFocusStore.request("GOAL-9"));
    await screen.findByTestId("tasks-goals");
    const urls = fetchMock.mock.calls.map(([input]) => String(input));
    expect(urls.filter((u) => u.includes("/api/v1/task-center/goals?")).length).toBe(1);
  });

  it("GoalProgress：接续冲突提示与补证询问用尽文案按投影事实展示", async () => {
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) return jsonResponse(goalPage([]));
      if (url.endsWith("/api/v1/task-center/goals/GOAL-P1")) {
        return jsonResponse({
          ...goalDetail("GOAL-P1"),
          continuation_notice_code: "completion_conflict",
          continuation_notice: "目标仍在进行，完成状态写入冲突。尚未确认下一次接续。",
          followup_limit: 4,
          dispatch_plan: [
            {
              id: "T1",
              title: "子任务",
              state: "followup_sent",
              followup_attempt: 4,
              followup_queue_status: "completed",
              followup_exhausted: true,
              next_due: null,
            },
          ],
        });
      }
      return jsonResponse({});
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set(["s1"])} canAssist={() => false} onAssist={() => {}} />);
    await screen.findByText("当前快照没有匹配目标");
    act(() => goalFocusStore.request("GOAL-P1"));
    const byId = await screen.findByTestId("goal-detail-by-id");
    await waitFor(() => expect(byId).toHaveTextContent("目标仍在进行，完成状态写入冲突。尚未确认下一次接续。"));
    expect(byId).toHaveTextContent("已用完 4 次补证询问。系统仍会检查新证据，不再自动催问。");
    expect(byId).not.toHaveTextContent("后台巡查持续跟进");
  });
});
