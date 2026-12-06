// V12-D2-27：跳转「在任务中心打开目标详情」后，聚焦行必须被滚入可见区（详情定位）。
// 契约来源（只读核验，非推测）：
//   - 任务中心主体是滚动容器：conversation.css:2028-2050 `.v2-evo-body{overflow-y:auto}` /
//     `.v2-evo-body.v2-lane-board-scroll{overflow:auto}`；
//   - 目标行渲染在该容器内容末尾，上方还有交付状态、P1 占位、入口按钮、计数、degraded 列表与筛选；
//   - 跳转链路（goalFocus.ts / TasksCenter.tsx:167 / GoalProgress.tsx:25）只切子视图与选中态，
//     没有任何把聚焦行滚入可见区的动作 → 跳转后详情默认不在可见区。
// 修复只对「跳转聚焦请求」滚动；手动点行不滚动（用户已在可见区）。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { GoalProgress } from "./components/tasks/GoalProgress";
import { goalFocusStore } from "./core/goalFocus";
import { clearAuthRequired } from "./core/authSession";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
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

const scrollCalls: Array<{ el: Element; opts: unknown }> = [];

beforeEach(() => {
  localStorage.clear();
  clearAuthRequired();
  goalFocusStore.reset();
  scrollCalls.length = 0;
  Object.defineProperty(Element.prototype, "scrollIntoView", {
    configurable: true,
    writable: true,
    value: function (this: Element, opts?: unknown) {
      scrollCalls.push({ el: this, opts });
    },
  });
});

afterEach(() => {
  cleanup();
  clearAuthRequired();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function installFetch(action: (url: string) => Response | undefined) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const response = action(url);
    if (response) return response;
    return jsonResponse({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("V12-D2-27：目标详情定位（跳转后滚入可见区）", () => {
  it("聚焦请求到达且聚焦行渲染后 → 对该行调用 scrollIntoView({block:'start'})", async () => {
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) {
        return jsonResponse(goalPage([{ goal_id: "GOAL-IN", objective: "页内目标", status: "active", owner_session_id: "s1" }]));
      }
      if (url.endsWith("/api/v1/task-center/goals/GOAL-FAR")) return jsonResponse(goalDetail("GOAL-FAR"));
      return jsonResponse({}, 404);
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set(["s1"])} canAssist={() => false} onAssist={() => {}} />);
    await screen.findByTestId("goal-row");
    expect(scrollCalls).toHaveLength(0);
    act(() => goalFocusStore.request("GOAL-FAR"));
    const byId = await screen.findByTestId("goal-detail-by-id");
    await waitFor(() => expect(byId).toHaveTextContent("检查点事实"));
    const rows = screen.getAllByTestId("goal-row");
    const focusedRow = rows[rows.length - 1];
    await waitFor(() => {
      expect(scrollCalls.length).toBeGreaterThan(0);
      const last = scrollCalls[scrollCalls.length - 1];
      expect(last.el).toBe(focusedRow);
      expect(last.opts).toMatchObject({ block: "start" });
    });
  });

  it("手动点开列表内目标行 → 不触发滚动（用户已在可见区）", async () => {
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) {
        return jsonResponse(goalPage([{ goal_id: "GOAL-IN", objective: "页内目标", status: "active", owner_session_id: "s1" }]));
      }
      if (url.endsWith("/api/v1/task-center/goals/GOAL-IN")) return jsonResponse(goalDetail("GOAL-IN"));
      return jsonResponse({}, 404);
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set(["s1"])} canAssist={() => false} onAssist={() => {}} />);
    const row = await screen.findByTestId("goal-row");
    const toggle = row.querySelector("button");
    expect(toggle).not.toBeNull();
    fireEvent.click(toggle as HTMLButtonElement);
    await screen.findByTestId("goal-detail");
    expect(scrollCalls).toHaveLength(0);
  });
});

// V12-D2-30①：跳转后上方区块异步增长（交付状态/异常块/筛选等）会把已对齐的聚焦行推离容器顶部。
// 契约：首次无条件滚动；其后只在上方 DOM 变更、且用户尚未滚动时重新对齐；受次数上界约束。
describe("V12-D2-30①：上方异步内容增长后的重新对齐（有界、不抢用户滚动）", () => {
  async function focusFarGoal(): Promise<number> {
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) {
        return jsonResponse(goalPage([{ goal_id: "GOAL-IN", objective: "页内目标", status: "active", owner_session_id: "s1" }]));
      }
      if (url.endsWith("/api/v1/task-center/goals/GOAL-FAR")) return jsonResponse(goalDetail("GOAL-FAR"));
      return jsonResponse({}, 404);
    });
    render(<GoalProgress openSession={() => {}} knownSessionIds={new Set(["s1"])} canAssist={() => false} onAssist={() => {}} />);
    await screen.findByTestId("goal-row");
    act(() => goalFocusStore.request("GOAL-FAR"));
    await screen.findByTestId("goal-detail-by-id");
    await waitFor(() => expect(scrollCalls.length).toBeGreaterThan(0));
    return scrollCalls.length;
  }

  function growAbove(): void {
    act(() => {
      const filler = document.createElement("div");
      filler.setAttribute("data-testid", "async-above");
      filler.textContent = "上方异步区块";
      document.body.appendChild(filler);
    });
  }

  it("上方内容异步增长（用户未滚动）→ 重新对齐", async () => {
    const before = await focusFarGoal();
    growAbove();
    await waitFor(() => expect(scrollCalls.length).toBeGreaterThan(before));
  });

  it("用户一旦滚动 → 不再重新对齐（不抢滚动焦点）", async () => {
    const before = await focusFarGoal();
    fireEvent.wheel(window, { deltaY: 120 });
    growAbove();
    await new Promise((r) => setTimeout(r, 40));
    expect(scrollCalls.length).toBe(before);
  });

  it("重新对齐有上界（不无限滚动）", async () => {
    await focusFarGoal();
    for (let i = 0; i < 20; i += 1) {
      growAbove();
      await new Promise((r) => setTimeout(r, 5));
    }
    expect(scrollCalls.length).toBeLessThanOrEqual(6);
  });
});
