// Super-Agent Web 任务中心 P0 回归（DESIGN-20261126 §6）：
// 计数仅在有真实字段来源时显示；任务绑定（唯一可导航/缺失禁用/冲突拒绝/跨工作区禁用）；
// 筛选按真实字段；P1 占位诚实；左栏 sa-entry 入口；无重复轮询（单订阅）。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { TasksCenter } from "./components/tasks/TasksCenter";
import { Sidebar } from "./components/sidebar/Sidebar";
import { mainViewStore, sessionStore, sidebarViewStore } from "./core/stores";
import { __resetCapabilitiesForTest } from "./core/capabilities";

const h = vi.hoisted(() => {
  const listeners: Array<(value: Record<string, unknown> | null) => void> = [];
  let subscribeCalls = 0;
  return {
    reset: () => {
      listeners.length = 0;
      subscribeCalls = 0;
    },
    subscribeCalls: () => subscribeCalls,
    push: (value: Record<string, unknown> | null) => {
      for (const listener of [...listeners]) listener(value);
    },
    subscribe: (listener: (value: Record<string, unknown> | null) => void) => {
      subscribeCalls += 1;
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

const sessions = [
  {
    session_id: "cur-1", title: "当前会话", channel: "web", message_count: 1, pinned: false,
    status: "active", created_at: "2026-11-26T00:00:00Z", updated_at: "2026-11-26T00:00:00Z",
    last_message_preview: "x",
  },
  {
    session_id: "cur-2", title: "另一本工作区会话", channel: "web", message_count: 1, pinned: false,
    status: "active", created_at: "2026-11-26T00:00:00Z", updated_at: "2026-11-26T00:00:00Z",
    last_message_preview: "y",
  },
];

const board = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  generated_at: "2026-11-26T00:10:00+08:00",
  degraded: [],
  overlaps: [],
  deployment: { in_sync: true },
  lanes: [
    { lane_id: "l-bound", branch: "feat/a", goal_id: "G-BOUND", lane_role: "main", status: "active",
      head_sha: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", base_main_sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      verify_ref: "", priority: "normal", paths: [], last_activity: "2026-11-26T00:05:00+08:00" },
    { lane_id: "l-unbound", branch: "feat/b", goal_id: "G-UNBOUND", lane_role: "main", status: "verifying",
      head_sha: "cccccccccccccccccccccccccccccccccccccccc", base_main_sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      verify_ref: "", priority: "normal", paths: [], last_activity: "2026-11-26T00:04:00+08:00" },
    { lane_id: "l-foreign", branch: "feat/c", goal_id: "G-FOREIGN", lane_role: "main", status: "active",
      head_sha: "dddddddddddddddddddddddddddddddddddddddd", base_main_sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      verify_ref: "", priority: "normal", paths: [], last_activity: "2026-11-26T00:03:00+08:00" },
    { lane_id: "l-conflict", branch: "feat/d", goal_id: "G-CONFLICT", lane_role: "main", status: "active",
      head_sha: "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", base_main_sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      verify_ref: "", priority: "normal", paths: [], last_activity: "2026-11-26T00:02:00+08:00" },
  ],
  channel: {
    active_lanes: 4,
    pending_help: 1,
    blocking_help: 1,
    merging_pending: 2,
    sessions: [
      { lane_id: "l-bound", goal_id: "G-BOUND", session_id: "cur-1" },
      { lane_id: "l-foreign", goal_id: "G-FOREIGN", session_id: "other-ws-9" },
      { lane_id: "l-conflict", goal_id: "G-CONFLICT", session_id: "dup-a" },
      { lane_id: "l-conflict", goal_id: "G-CONFLICT", session_id: "dup-b" },
    ],
    help_items: [
      { id: "h1", need: "block", topic: "需要裁决", from_session: "someone", to_session: "", lane_id: "l-unbound", since: "2026-11-26T00:06:00+08:00" },
    ],
  },
  ...over,
});

async function mountTasks(): Promise<void> {
  render(<TasksCenter />);
  await screen.findByTestId("tasks-center");
  act(() => {
    h.push(board());
  });
}

beforeEach(() => {
  h.reset();
  __resetCapabilitiesForTest();
  mainViewStore.setView("tasks");
  sidebarViewStore.setView("lanes");
  sessionStore.setSessions(sessions as never);
  sessionStore.setCurrentSession("cur-1");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }) as Response),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStore.setCurrentSession("");
  sessionStore.setSessions([]);
  mainViewStore.setView("chat");
});

describe("TasksCenter 计数与数据诚实", () => {
  it("有字段的计数显示；channel 缺失时明示不可用且不当作 0", async () => {
    await mountTasks();
    expect(screen.getByTestId("tasks-count-active")).toHaveTextContent("4");
    expect(screen.getByTestId("tasks-count-blocking")).toHaveTextContent("1");
    expect(screen.getByTestId("tasks-count-merging")).toHaveTextContent("2");
    act(() => {
      h.push({ generated_at: "t", lanes: [] }); // 无 channel 段
    });
    expect(screen.queryByTestId("tasks-count-active")).toBeNull();
    expect(screen.getByTestId("tasks-counts-missing")).toBeInTheDocument();
  });

  it("P1 占位诚实呈现：能力未就绪，不伪造派工入口", async () => {
    await mountTasks();
    const p1 = screen.getByTestId("tasks-p1-placeholder");
    expect(p1).toHaveTextContent("能力未就绪");
    expect(p1.querySelector("button")).toBeNull();
  });
});

describe("任务绑定纪律", () => {
  it("唯一绑定且本工作区：可导航，点击切 chat 并设置当前会话", async () => {
    await mountTasks();
    const rows = screen.getAllByTestId("task-row");
    const boundRow = rows.find((r) => r.textContent?.includes("G-BOUND"))!;
    fireEvent.click(boundRow.querySelector('[data-testid="task-open-session"]')!);
    expect(sessionStore.getState().currentSessionId).toBe("cur-1");
    expect(mainViewStore.getState().view).toBe("chat");
  });

  it("未绑定会话的任务：打开会话禁用", async () => {
    await mountTasks();
    const rows = screen.getAllByTestId("task-row");
    const unboundRow = rows.find((r) => r.textContent?.includes("G-UNBOUND"))!;
    expect(unboundRow.querySelector('[data-testid="task-open-session"]')).toBeDisabled();
    expect(unboundRow.querySelector('[data-testid="task-assist"]')).toBeNull();
  });

  it("冲突绑定（同 lane 两会话）：拒绝导航并明示需人工处理", async () => {
    await mountTasks();
    const rows = screen.getAllByTestId("task-row");
    const conflictRow = rows.find((r) => r.textContent?.includes("G-CONFLICT"))!;
    expect(conflictRow.querySelector('[data-testid="task-conflict"]')).toBeInTheDocument();
    expect(conflictRow.querySelector('[data-testid="task-open-session"]')).toBeDisabled();
  });

  it("跨工作区绑定：scope 热修复验证前禁用并给出原因", async () => {
    await mountTasks();
    const rows = screen.getAllByTestId("task-row");
    const foreignRow = rows.find((r) => r.textContent?.includes("G-FOREIGN"))!;
    const btn = foreignRow.querySelector('[data-testid="task-open-session"]') as HTMLButtonElement;
    expect(btn).toBeDisabled();
    expect(btn.title).toContain("跨工作区");
  });
});

describe("筛选按真实字段", () => {
  it("待我处理 = help_items 命中；本会话 = 绑定等于当前会话", async () => {
    await mountTasks();
    fireEvent.click(screen.getByTestId("tasks-filter-mine"));
    let rows = screen.getAllByTestId("task-row");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("G-UNBOUND"); // help_items 落在该 lane
    fireEvent.click(screen.getByTestId("tasks-filter-current"));
    rows = screen.getAllByTestId("task-row");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("G-BOUND"); // 绑定 cur-1
    fireEvent.click(screen.getByTestId("tasks-filter-all"));
    expect(screen.getAllByTestId("task-row").length).toBe(4);
  });

  it("同一任务的后续协助项命中当前会话时，不被首条无关协助项遮蔽", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as { help_items: unknown[] };
    channel.help_items = [
      { id: "other", need: "info", topic: "无关请求", to_session: "cur-2", lane_id: "l-unbound" },
      { id: "mine", need: "block", topic: "当前会话需要处理", to_session: "cur-1", lane_id: "l-unbound" },
    ];
    act(() => h.push(snapshot));
    fireEvent.click(screen.getByTestId("tasks-filter-mine"));
    const rows = screen.getAllByTestId("task-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("当前会话需要处理");
  });

  it("筛选无结果时显示空态而非静默空白", async () => {
    await mountTasks();
    act(() => {
      // review P2-3：store 变更同样在 act() 内（确定性断言，消 React
      // "not wrapped in act(...)" 告警）
      sessionStore.setCurrentSession("cur-2");
      h.push(board());
    });
    fireEvent.click(screen.getByTestId("tasks-filter-current"));
    expect(screen.getByTestId("tasks-empty")).toHaveTextContent("当前筛选下没有任务");
  });
});

describe("订阅与轮询纪律", () => {
  it("挂载仅一次共享订阅（零新增轮询通道）", async () => {
    await mountTasks();
    expect(h.subscribeCalls()).toBe(1);
  });
});

describe("左栏入口与导航", () => {
  it("sa-entry 存在于紧凑工具区；点击切 tasks 视图；任务中心可打开既有协同看板", async () => {
    mainViewStore.setView("chat");
    render(<Sidebar collapsed={false} />);
    await screen.findByTestId("sidebar-tools");
    const entry = screen.getByTestId("sa-entry");
    fireEvent.click(entry);
    expect(mainViewStore.getState().view).toBe("tasks");
    expect(entry.className).toContain("active");
    // 打开既有看板
    act(() => {
      h.push(board());
    });
    render(<TasksCenter />);
    await screen.findByTestId("tasks-center");
    fireEvent.click(screen.getByTestId("tasks-open-board"));
    expect(sidebarViewStore.getState().view).toBe("lanes");
  });
});
