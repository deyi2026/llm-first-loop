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

// V12-C55 P1 修复回归：消费者身份持久消费 seq（每个请求对每个消费方只消费一次）。
// P1 场景：跳转请求消费后视图切走（组件卸载、store 不复位），用户手动切回任务中心时
// remount 组件重放旧请求 → 强制切子视图/滚动对齐（重复消费）。
// 修复不引入时间窗：身份消费记录跨 remount 存活，快速/慢速 remount 行为一致。
describe("V12-C55 P1：身份持久消费——remount 不重放、慢挂载不丢请求、连续 jump 不吞请求", () => {
  const props = {
    openSession: () => {},
    knownSessionIds: new Set(["s1"]),
    canAssist: () => false,
    onAssist: () => {},
  };
  const fetchGoals = () =>
    installFetch((url) => {
      if (url.includes("/api/v1/task-center/goals?")) {
        return jsonResponse(goalPage([{ goal_id: "GOAL-IN", objective: "页内目标", status: "active", owner_session_id: "s1" }]));
      }
      if (url.endsWith("/api/v1/task-center/goals/GOAL-FAR")) return jsonResponse(goalDetail("GOAL-FAR"));
      return jsonResponse({}, 404);
    });

  it("消费→卸载→立即 remount（快速，无时间前跳）：已消费请求不重放", async () => {
    fetchGoals();
    const first = render(<GoalProgress {...props} />);
    await screen.findByTestId("goal-row");
    act(() => goalFocusStore.request("GOAL-FAR"));
    await screen.findByTestId("goal-detail-by-id"); // 首次消费 ✓（滚动已计入基线）
    const scrollBefore = scrollCalls.length;
    expect(scrollBefore).toBeGreaterThanOrEqual(1);
    first.unmount(); // 卸载且不 reset：store 残留 goalId=GOAL-FAR, seq=N
    render(<GoalProgress {...props} />); // 立即 remount：身份已记录 seq=N → 不重放
    await screen.findByTestId("goal-row");
    expect(screen.queryByTestId("goal-detail-by-id")).toBeNull();
    expect(scrollCalls.length).toBe(scrollBefore); // 不再触发新的滚动对齐
  });

  it("请求先于挂载到达（延迟首次挂载/卸载期间新请求）：挂载后照常补消费，不丢真实请求", async () => {
    fetchGoals();
    act(() => goalFocusStore.request("GOAL-FAR")); // 无组件挂载时请求到达
    render(<GoalProgress {...props} />);
    await screen.findByTestId("goal-detail-by-id"); // 补消费 ✓
    const rows = screen.getAllByTestId("goal-row");
    expect(rows[rows.length - 1]).toHaveTextContent("GOAL-FAR");
  });

  it("连续同 goal 显式 jump：第二次请求被消费（消费记录推进），remount 不重放任何旧请求", async () => {
    fetchGoals();
    const first = render(<GoalProgress {...props} />);
    await screen.findByTestId("goal-row");
    act(() => goalFocusStore.request("GOAL-FAR"));
    await screen.findByTestId("goal-detail-by-id");
    const scrollAfterFirst = scrollCalls.length;
    act(() => goalFocusStore.request("GOAL-FAR")); // 同 goal 显式再跳：消费记录推进到 seq2
    await waitFor(() => expect(scrollCalls.length).toBeGreaterThan(scrollAfterFirst)); // 第二次消费触发新的滚动对齐（直接证据）
    const scrollAfterSecond = scrollCalls.length;
    first.unmount();
    render(<GoalProgress {...props} />);
    await screen.findByTestId("goal-row");
    expect(screen.queryByTestId("goal-detail-by-id")).toBeNull();
    expect(scrollCalls.length).toBe(scrollAfterSecond); // remount 不重放任何旧请求
  });
});
