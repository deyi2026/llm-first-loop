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

  it("自主派工与可选智能规划说明，不伪造派工结果", async () => {
    await mountTasks();
    const p1 = screen.getByTestId("tasks-p1-placeholder");
    expect(p1).toHaveTextContent("自主派工无需主统筹");
    expect(p1.querySelector("button")).toBeNull();
  });
});

describe("任务中心计数真实下钻", () => {
  it("阻塞独立列表保留无在途 Lane 的请求，来源和目标按真实会话导航", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as Record<string, unknown>;
    channel.help_items = [
      { id: "orphan", need: "block", topic: "历史 Lane 的未决阻塞", from_session: "cur-2", to_session: "cur-1", lane_id: "closed-lane" },
      { id: "info", need: "info", topic: "普通协助", from_session: "foreign", to_session: "", lane_id: "" },
    ];
    channel.pending_help = 2;
    act(() => h.push(snapshot));
    fireEvent.click(screen.getByTestId("tasks-count-blocking"));
    expect(screen.getAllByTestId("task-help-row")).toHaveLength(1);
    expect(screen.getByTestId("tasks-help-list")).toHaveTextContent("未关联在途 Lane");
    fireEvent.click(screen.getByRole("button", { name: "打开来源会话" }));
    expect(sessionStore.getState().currentSessionId).toBe("cur-2");
    fireEvent.click(screen.getByTestId("tasks-count-help"));
    expect(screen.getAllByTestId("task-help-row")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "打开来源会话" })[1]).toBeDisabled();
    fireEvent.click(screen.getByTestId("tasks-count-active"));
    expect(screen.getAllByTestId("task-row")).toHaveLength(4);
  });
  it("真实零值可点击；合并队列显示空态；待决策不冒充审批", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as Record<string, unknown>;
    channel.merging_pending = 0;
    channel.needs_decision = 1;
    act(() => h.push(snapshot));
    expect(screen.getByTestId("tasks-count-merging")).toHaveTextContent("0");
    fireEvent.click(screen.getByTestId("tasks-count-merging"));
    expect(screen.getByTestId("tasks-empty")).toHaveTextContent("没有合并中的 Lane");
    expect(screen.getByTestId("tasks-count-decision")).toHaveTextContent("待决策");
    expect(screen.getByTestId("tasks-count-decision")).not.toHaveTextContent("待审批");
    fireEvent.click(screen.getByTestId("tasks-count-decision"));
    expect(screen.getByTestId("tasks-decision-list")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "阻塞 1 · 查看详情" }));
    expect(screen.getByTestId("tasks-help-list")).toBeInTheDocument();
  });
  it("独立协助列表分页，不一次渲染全部历史", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as Record<string, unknown>;
    channel.help_items = Array.from({length: 60}, (_, i) => ({id: `h${i}`, need: "info", topic: `请求${i}`, lane_id: ""}));
    channel.pending_help = 60;
    act(() => h.push(snapshot));
    fireEvent.click(screen.getByTestId("tasks-count-help"));
    expect(screen.getAllByTestId("task-help-row")).toHaveLength(25);
    fireEvent.click(screen.getByTestId("tasks-help-more"));
    expect(screen.getAllByTestId("task-help-row")).toHaveLength(50);
  });
  it("终态回执待核对时保留来源导航，但禁止直接协调重放", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as Record<string, unknown>;
    channel.help_items = [{id: "uncertain", need: "block", topic: "回执损坏", from_session: "cur-1", to_session: "cur-2", lane_id: "old", terminal_unconfirmed: true}];
    act(() => h.push(snapshot));
    fireEvent.click(screen.getByTestId("tasks-count-blocking"));
    expect(screen.getByTestId("tasks-help-list")).toHaveTextContent("终态待核对");
    expect(screen.getByRole("button", {name: "打开来源会话"})).toBeEnabled();
    expect(screen.queryByRole("button", {name: "协调目标"})).toBeNull();
  });
  it("协助数据不可用时不展示虚假零值", async () => {
    await mountTasks();
    const snapshot = board();
    const channel = snapshot.channel as Record<string, unknown>;
    channel.help_available = false;
    channel.pending_help = 0;
    channel.blocking_help = 0;
    act(() => h.push(snapshot));
    expect(screen.queryByTestId("tasks-count-blocking")).toBeNull();
    expect(screen.queryByTestId("tasks-count-help")).toBeNull();
  });
});

describe("短 Router 规划预览", () => {
  it("配置缺失时不发送规划或派工请求", async () => {
    const fetcher=vi.fn(async()=>({ok:true,status:200,json:async()=>({available:false})}) as Response);
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();fireEvent.click(screen.getByTestId("tasks-planner-entry"));
    expect(await screen.findByText("短 Router 尚未配置或未启用。")).toBeInTheDocument();
    expect(screen.getByRole("button",{name:"生成任务计划"})).toBeDisabled();
    expect(fetcher.mock.calls.length).toBeGreaterThan(0);
  });
  it("只提交用户选定会话，计划草案不显示已派工", async () => {
    const fetcher=vi.fn(async (url:string,_options?:RequestInit)=>({ok:true,status:200,json:async()=>url.endsWith("/status")?{available:true}:{state:"preview",tasks:[{id:"T1",title:"核对",instruction:"只读",acceptance:["证据"],depends_on:[],target_session:"cur-1"}],attempts:[],elapsed_ms:123}}) as Response);
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();fireEvent.click(screen.getByTestId("tasks-planner-entry"));
    const objective=await screen.findByRole("textbox",{name:"总体目标"});
    await act(async()=>{});
    fireEvent.change(objective,{target:{value:"核对总体目标"}});
    const choices=screen.getAllByRole("checkbox");fireEvent.click(choices[0]);
    fireEvent.click(screen.getByRole("button",{name:"生成任务计划"}));
    expect(await screen.findByTestId("goal-plan-preview")).toHaveTextContent("未派工");
    expect(screen.getByTestId("goal-plan-task")).toHaveTextContent("验收：证据");
    const writes=fetcher.mock.calls.filter(([,o])=>o?.method==="POST");
    expect(writes).toHaveLength(1);
    expect(writes[0][0]).toBe("/api/v1/task-center/planner/preview");
    expect(JSON.parse(String(writes[0][1]?.body)).session_ids).toHaveLength(1);
  });
  it("显示真实规划失败原因和替补回执，不自动派工", async () => {
    const fetcher=vi.fn(async (url:string,_options?:RequestInit)=>url.endsWith("/status")?{ok:true,status:200,json:async()=>({available:true})}:{ok:false,status:503,json:async()=>({detail:{code:"invalid_plan",attempts:[{requested_model:"primary",result:"invalid_plan",reason:"invalid_json",elapsed_ms:12},{requested_model:"backup",result:"invalid_plan",reason:"invalid_dependencies",elapsed_ms:15}]}})} as Response);
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();fireEvent.click(screen.getByTestId("tasks-planner-entry"));
    const objective=await screen.findByRole("textbox",{name:"总体目标"});
    await act(async()=>{});
    fireEvent.change(objective,{target:{value:"核对总体目标"}});
    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    fireEvent.click(screen.getByRole("button",{name:"生成任务计划"}));
    expect(await screen.findByTestId("goal-plan-failed-attempts")).toHaveTextContent("primary · invalid_plan (invalid_json)");
    expect(screen.getByTestId("goal-plan-failed-attempts")).toHaveTextContent("backup · invalid_plan (invalid_dependencies)");
    expect(screen.queryByTestId("goal-plan-preview")).not.toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([,o])=>o?.method==="POST")).toHaveLength(1);
  });
  it("无 Router 时手动编排并确认多任务依赖", async () => {
    const fetcher=vi.fn(async (url:string,options?:RequestInit)=>{
      if(url.endsWith("/status"))return {ok:true,status:200,json:async()=>({available:false,manual_available:true,scope_token:"a".repeat(64)})} as Response;
      const body=JSON.parse(String(options?.body));
      return {ok:true,status:200,json:async()=>({state:"confirmed",goal_id:`GOAL-PLAN-${body.operation_id}`,goal_status:"active",dispatch:{state:"pending"}})} as Response;
    });
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();fireEvent.click(screen.getByTestId("tasks-planner-entry"));
    const objective=await screen.findByRole("textbox",{name:"总体目标"});await act(async()=>{});
    fireEvent.change(objective,{target:{value:"明确目标"}});fireEvent.click(screen.getAllByRole("checkbox")[0]);
    expect(screen.getByRole("button",{name:"生成任务计划"})).toBeDisabled();
    fireEvent.click(screen.getByRole("button",{name:"手动编排任务（无需模型）"}));
    expect(screen.getByRole("button",{name:"确认计划并自动派工"})).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox",{name:"T1 验收条件"}),{target:{value:"真实证据"}});
    fireEvent.click(screen.getByRole("button",{name:"添加任务"}));
    fireEvent.change(screen.getByRole("textbox",{name:"T2 任务标题"}),{target:{value:"集成验收"}});
    fireEvent.change(screen.getByRole("textbox",{name:"T2 执行内容"}),{target:{value:"检查集成结果"}});
    fireEvent.change(screen.getByRole("textbox",{name:"T2 验收条件"}),{target:{value:"集成证据"}});
    fireEvent.change(screen.getByRole("textbox",{name:"T2 前置任务"}),{target:{value:"T1"}});
    fireEvent.click(screen.getByRole("button",{name:"确认计划并自动派工"}));
    expect(await screen.findByTestId("goal-plan-confirmed")).toHaveTextContent("正式计划已登记");
    const calls=fetcher.mock.calls.filter(([u])=>u.endsWith("/confirm"));
    expect(calls).toHaveLength(1);expect(fetcher.mock.calls.some(([u])=>u.endsWith("/preview"))).toBe(false);
    const body=JSON.parse(String(calls[0][1]?.body));expect(body.tasks[1].depends_on).toEqual(["T1"]);expect(body).not.toHaveProperty("owner_session");
  });
  it("确认前无派工，确认回执未知时复用同一操作号", async () => {
    const fetcher=vi.fn(async (url:string,options?:RequestInit)=>{
      if(url.endsWith("/status"))return {ok:true,status:200,json:async()=>({available:true})} as Response;
      if(url.endsWith("/preview"))return {ok:true,status:200,json:async()=>({state:"preview",tasks:[{id:"T1",title:"核对",instruction:"只读",acceptance:["证据"],depends_on:[],target_session:"cur-1"}],attempts:[],elapsed_ms:123,scope_token:"a".repeat(64)})} as Response;
      const body=JSON.parse(String(options?.body));
      const confirmations=fetcher.mock.calls.filter(([u])=>u.endsWith("/confirm"));
      if(confirmations.length===1)return {ok:false,status:503,json:async()=>({detail:"unconfirmed"})} as Response;
      return {ok:true,status:200,json:async()=>({state:"confirmed",goal_id:`GOAL-PLAN-${body.operation_id}`,goal_status:"active",dispatch:{state:"pending"}})} as Response;
    });
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();fireEvent.click(screen.getByTestId("tasks-planner-entry"));
    const objective=await screen.findByRole("textbox",{name:"总体目标"});await act(async()=>{});
    fireEvent.change(objective,{target:{value:"总体目标"}});fireEvent.click(screen.getAllByRole("checkbox")[0]);
    fireEvent.click(screen.getByRole("button",{name:"生成任务计划"}));
    await screen.findByTestId("goal-plan-preview");
    expect(fetcher.mock.calls.filter(([u])=>u.endsWith("/confirm"))).toHaveLength(0);
    expect(screen.queryByRole("combobox",{name:"主统筹会话"})).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button",{name:"确认计划并自动派工"}));
    await screen.findByText(/确认未取得回执/);
    expect(screen.getByRole("textbox",{name:"总体目标"})).toBeDisabled();
    fireEvent.click(screen.getByRole("button",{name:"核对并重试同一确认"}));
    expect(await screen.findByTestId("goal-plan-confirmed")).toHaveTextContent("正式计划已登记");
    const requests=fetcher.mock.calls.filter(([u])=>u.endsWith("/confirm")).map(([,o])=>JSON.parse(String(o?.body)));
    expect(requests).toHaveLength(2);expect(requests[0]).toEqual(requests[1]);expect(requests[0]).not.toHaveProperty("owner_session");
  });
});

describe("Goal 进度与直接派工", () => {
  it("重复选择当前目标筛选不清空已加载列表", async () => {
    const goal = {goal_id:"G1", objective:"测试目标", status:"active", owner_session_id:"cur-1", updated_at:"2026-11-26T00:00:00Z"};
    const fetcher = vi.fn(async () => ({ok:true,status:200,json:async()=>({available:true,goals:[goal],visible_count:1,has_more:false,window_truncated:false,degraded:[]})}) as Response);
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();
    fireEvent.click(screen.getByTestId("tasks-goal-entry"));
    await screen.findByRole("button",{name:"测试目标"});
    fireEvent.click(screen.getByRole("button",{name:"进行中"}));
    expect(screen.getByRole("button",{name:"测试目标"})).toBeInTheDocument();
    expect(screen.queryByText("读取目标中…")).not.toBeInTheDocument();
    expect(screen.getByText("最后更新：2026-11-26T00:00:00Z")).toBeInTheDocument();
  });
  it("从真实接口按需加载 Goal 任务，不提前读取详情", async () => {
    const goal = {goal_id:"G1", objective:"测试目标", status:"active", owner_session_id:"cur-1"};
    const fetcher = vi.fn(async (url: string) => ({ok:true,status:200,json:async()=>url.includes("/goals/G1")?{...goal,task_data_available:true,task_count:1,done_count:0,ready_count:1,open_count:1,tasks:[{task_id:"T1",title:"真实任务",status:"pending",frontier_state:"ready",acceptance:["验收条件"]}],degraded:[]}:{available:true,goals:[goal],visible_count:1,has_more:false,window_truncated:false,degraded:[]}}) as Response);
    vi.stubGlobal("fetch",fetcher);
    await mountTasks();
    fireEvent.click(screen.getByTestId("tasks-goal-entry"));
    const b=await screen.findByRole("button",{name:"测试目标"});
    expect(fetcher.mock.calls.filter(([url])=>url.includes("/goals/G1"))).toHaveLength(0);
    fireEvent.click(b);
    expect(await screen.findByTestId("goal-task")).toHaveTextContent("真实任务");
    expect(screen.getByTestId("goal-detail")).toHaveTextContent("已完成 0 / 1");
  });
  it("已知会话直接派工不冒充短 Router", async () => {
    await mountTasks();
    fireEvent.click(screen.getByTestId("tasks-direct-dispatch"));
    expect(screen.getByTestId("tasks-p1-placeholder")).toHaveTextContent("自主派工无需主统筹");
    expect(screen.getByTestId("coordination-action")).toHaveTextContent("cur-1");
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

it("闭环协调登记后显示真实回执并允许人工核验关闭", async () => {
  let caseId="";
  let closed=false;
  const fetcher=vi.fn(async (url:string,options?:RequestInit)=>{
    const body=options?.body?JSON.parse(String(options.body)):{};
    if(url.endsWith("/coordination")&&options?.method==="POST")caseId=body.case_id;
    if(url.includes("/resolve"))closed=true;
    const row={case_id:caseId,session_id:"cur-1",state:closed?"closed":"awaiting_verification",attempt:1,queue_status:"completed",feedback:{user_event_seq:10,model_request_seq:11,model_feedback_seq:12,model:"glm-test",final_reply_verified:true,final_reply_seq:13,run_end_seq:14,run_end_reason:"completed"},...(closed?{closure:{authority:"human_confirmation",evidence:body.evidence}}:{})};
    const data=url.includes("/coordination")?(options?.method==="POST"?row:{cases:caseId?[row]:[]}):{};
    return {ok:true,status:200,json:async()=>data} as Response;
  });
  vi.stubGlobal("fetch",fetcher);
  await mountTasks();
  fireEvent.click(screen.getByTestId("tasks-direct-dispatch"));
  fireEvent.change(screen.getByLabelText("协助指令"),{target:{value:"核验交付结果"}});
  fireEvent.click(screen.getByRole("button",{name:"闭环协调（自动跟进）"}));
  expect(await screen.findByText(/已登记闭环协调事项/)).toBeInTheDocument();
  expect(await screen.findByText(/模型反馈：glm-test \/ 12/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("实际结果证据"),{target:{value:"已核对真实回执"}});
  fireEvent.click(screen.getByRole("button",{name:"确认实际结果并关闭"}));
  expect(await screen.findByText(/人工核验关闭/)).toBeInTheDocument();
  expect(fetcher.mock.calls.filter(([url,opt])=>url.endsWith("/coordination")&&opt?.method==="POST")).toHaveLength(1);
});


describe("TasksCenter 本地、远端跟踪与运行身份分离", () => {
  const local = "a".repeat(40), tracking = "b".repeat(40), desired = "c".repeat(40);
  const delivery = { local_main: { head: local }, remote_tracking: { head: tracking, remote_verified: false, freshness: "unknown" },
    comparison: { basis: "local_tracking_only", relation: "local_ahead", local_only_commits: 2, tracking_only_commits: 0 }, degraded: [] };
  it("shows local pending changes without claiming remote publication or runtime acceptance", async () => {
    await mountTasks();
    act(() => h.push(board({ main_head: tracking, delivery, runtime_convergence: { desired_generation: 480, desired_git_head: desired,
      services: { web: { state: "artifact_matches", git_head: desired, pid: 42, inferred: true }, feishu: { state: "update_required", git_head: tracking, pid: 43, inferred: true } } } })));
    const view = screen.getByTestId("tasks-delivery-overview");
    expect(view).toHaveTextContent("本地有待发布增量（相对跟踪引用）");
    expect(view).toHaveTextContent("未联网核验");
    expect(view).toHaveTextContent("本地独有提交 2");
    expect(view).toHaveTextContent("本地 main 与部署目标不同");
    expect(screen.getByTestId("tasks-delivery-service-web")).toHaveTextContent("工件匹配 · ccccccc · PID 42");
    expect(screen.getByTestId("tasks-delivery-service-feishu")).toHaveTextContent("待切换 · bbbbbbb · PID 43");
    expect(screen.getByTestId("tasks-delivery-service-wecom")).toHaveTextContent("待核验");
    expect(h.subscribeCalls()).toBe(1);
    act(() => h.push(null));
    expect(screen.queryByTestId("tasks-delivery-overview")).toBeNull();
    expect(screen.getByTestId("tasks-delivery-stale")).toHaveTextContent("待刷新");
  });
  it("shows deployed local main ahead of tracking without treating the legacy main_head as local main", async () => {
    await mountTasks();
    act(() => h.push(board({ main_head: tracking, delivery: { ...delivery, comparison: { ...delivery.comparison, local_only_commits: 9 } },
      runtime_convergence: { desired_generation: 481, desired_git_head: local } })));
    const view = screen.getByTestId("tasks-delivery-overview");
    expect(view).toHaveTextContent("本地有待发布增量（相对跟踪引用）");
    expect(view).toHaveTextContent("本地独有提交 9 · 跟踪独有提交 0");
    expect(view).toHaveTextContent("本地 main 与部署目标一致");
    expect(view).not.toHaveTextContent("发布差异待核对");
  });
  it("does not claim a coherent comparison when the tracking ref moved or is absent", async () => {
    await mountTasks();
    act(() => h.push(board({ main_head: desired, delivery })));
    expect(screen.getByTestId("tasks-delivery-overview")).toHaveTextContent("发布差异待核对");
    expect(screen.getByTestId("tasks-delivery-overview")).not.toHaveTextContent("本地独有提交 2");
    act(() => h.push(board({ main_head: tracking, delivery: { ...delivery, remote_tracking: { head: "" } }, runtime_convergence: { desired_git_head: local } })));
    expect(screen.getByTestId("tasks-delivery-overview")).toHaveTextContent("本地 main 与部署目标一致");
    expect(screen.getByTestId("tasks-delivery-overview")).toHaveTextContent("发布差异待核对");
    expect(screen.getByTestId("tasks-delivery-overview")).not.toHaveTextContent("本地独有提交 2");
  });
});
