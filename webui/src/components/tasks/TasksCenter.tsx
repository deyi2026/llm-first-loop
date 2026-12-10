// Super-Agent Web 任务中心（DESIGN-20261126-super-agent-web-product-v2.0 §4，P0）。
// 数据铁律：只消费共享 subscribeCoordinationBoard 快照（零新增轮询/账本）；
// 快照里没有的字段绝不臆造——计数仅在有真实字段来源时显示，缺失/陈旧/未登录分别如实呈现。
// 操作铁律：全部复用既有正式入口（会话导航/CoordinationAction/协同看板），
// 不复制审批引擎，不把普通主筹长 Run 冒充短 Router；P1 短 Router 未就绪时显式占位。

import { useCallback, useEffect, useMemo, useState } from "react";
import { mainViewStore, sessionStore, sidebarViewStore, useCurrentSessionId, useSessions } from "../../core/stores";
import {
  refreshCoordinationBoard,
  subscribeCoordinationBoard,
} from "../../core/coordinationBoard";
import { GoalProgress } from "./GoalProgress";
import { useGoalFocus } from "../../core/goalFocus";
import { GoalPlanner } from "./GoalPlanner";
import { isAuthRequired } from "../../core/authSession";
import { CoordinationAction, CoordinationCases, type CoordinationTarget } from "../sidebar/CoordinationAction";

interface LaneRow {
  lane_id: string;
  branch: string;
  goal_id: string;
  lane_role: string;
  status: string;
  head_sha: string;
  base_main_sha: string;
  verify_ref: string;
  priority: string;
  paths: string[];
  last_activity: string;
  base_is_broken?: boolean;
}

interface HelpItem {
  id: string;
  need: string;
  topic: string;
  from_session: string;
  to_session: string;
  lane_id: string;
  goal_id?: string;
  deadline?: string;
  terminal_unconfirmed?: boolean;
  since: string;
}

interface ChannelBlock {
  active_lanes?: number;
  pending_help?: number;
  blocking_help?: number;
  needs_decision?: number;
  merging_pending?: number;
  baseline_stale?: number;
  help_available?: boolean;
  lanes_available?: boolean;
  sessions?: Array<{ lane_id: string; goal_id: string; session_id: string }>;
  help_items?: HelpItem[];
}

interface DeliveryRefs {
  local_main?: { head?: string };
  remote_tracking?: { head?: string; remote_verified?: boolean; freshness?: string };
  comparison?: { basis?: string; relation?: string; local_only_commits?: number | null; tracking_only_commits?: number | null };
  degraded?: string[];
}

interface DeliveryRuntime {
  desired_generation?: number | null;
  desired_git_head?: string | null;
  services?: Record<string, { state?: string; git_head?: string | null; pid?: number | null; inferred?: boolean }>;
}

interface BoardResp {
  generated_at?: string;
  main_head?: string;
  delivery?: DeliveryRefs;
  runtime_convergence?: DeliveryRuntime | null;
  lanes?: LaneRow[];
  degraded?: string[];
  channel?: ChannelBlock | null;
}

type FilterKey = "all" | "mine" | "current";
type DetailView = "lanes" | "help" | "blocking" | "merging" | "baseline" | "decision" | "goals" | "planner" | "coordination";
const PAGE_SIZE = 25;

const FILTERS: Array<{ key: FilterKey; label: string }> = [
  { key: "all", label: "全部" },
  { key: "mine", label: "待我处理" },
  { key: "current", label: "本会话" },
];

function shortSha(sha: string | undefined | null): string {
  const s = String(sha || "").trim();
  return s ? s.slice(0, 7) : "—";
}

const STAGE_LABELS: Record<string, string> = {
  active: "进行中",
  verifying: "验证中",
  merging: "合并中",
  merged: "已合并",
  closed: "已关闭",
  abandoned: "已放弃",
};

function stageLabel(status: string): string {
  return STAGE_LABELS[status] ?? (status || "未知");
}

const DELIVERY_RELATION: Record<string, string> = {
  equal: "与本地远端跟踪引用一致",
  local_ahead: "本地有待发布增量（相对跟踪引用）",
  local_behind: "本地落后于跟踪引用（发布时对账）",
  diverged: "本地与跟踪引用分叉（发布时对账）",
  unknown: "发布差异待核对",
};
const SERVICE_STATE: Record<string, string> = {
  artifact_matches: "工件匹配", identity_matches_target: "身份匹配",
  update_required: "待切换", not_running: "未运行", unverified: "待核验",
};
const isFullSha = (sha: string | null | undefined): sha is string => typeof sha === "string" && /^[a-f0-9]{40}$/.test(sha);

/** Read-only display of distinct local, tracking and runtime facts. No completion or publish authority. */
function DeliveryOverview({ data, stale }: { data: BoardResp | null; stale: boolean }) {
  if (stale) return <div data-testid="tasks-delivery-stale" role="status" className="v2-task-meta">交付状态待刷新，不能确认当前发布或运行状态。</div>;
  const refs = data?.delivery;
  const runtime = data?.runtime_convergence;
  if (!refs && !runtime) return <div data-testid="tasks-delivery-unavailable" className="v2-task-meta">交付状态待读取（后端未提供投影）。</div>;
  const local = refs?.local_main?.head;
  const tracking = refs?.remote_tracking?.head;
  const comparison = refs?.comparison;
  // The legacy board main_head is the local origin/main tracking ref, not
  // refs/heads/main. Compare like with like to detect a tracking-ref race.
  // The delivery counts are already computed from the two exact observed SHAs.
  const coherent = isFullSha(local) && isFullSha(tracking) && tracking === data?.main_head && comparison?.basis === "local_tracking_only";
  const relation = coherent ? (DELIVERY_RELATION[comparison?.relation || "unknown"] ?? DELIVERY_RELATION.unknown) : DELIVERY_RELATION.unknown;
  const count = (n: number | null | undefined) => typeof n === "number" && Number.isSafeInteger(n) && n >= 0 ? n : "未知";
  const desired = runtime?.desired_git_head;
  const targetRelation = isFullSha(local) && isFullSha(desired)
    ? local === desired ? "本地 main 与部署目标一致" : "本地 main 与部署目标不同" : "本地与部署目标关系待核验";
  return <details className="v2-task-meta" data-testid="tasks-delivery-overview" style={{ padding: "6px 8px", whiteSpace: "normal", overflowWrap: "anywhere" }}>
    <summary style={{ cursor: "pointer", minHeight: 32 }}><strong>交付状态</strong> · {relation}</summary>
    <div>本地 main：<span title={local}>{isFullSha(local) ? shortSha(local) : "未知"}</span></div>
    <div>远端跟踪：<span title={tracking}>{isFullSha(tracking) ? shortSha(tracking) : "未知"}</span>（未联网核验）</div>
    {coherent && comparison?.relation !== "unknown" ? <div>本地独有提交 {count(comparison?.local_only_commits)} · 跟踪独有提交 {count(comparison?.tracking_only_commits)}</div> : null}
    <div>部署目标：gen {runtime?.desired_generation ?? "未知"} · <span title={desired ?? undefined}>{isFullSha(desired) ? shortSha(desired) : "未知"}</span> · {targetRelation}</div>
    <div>实际服务工件（运行清单推断，非功能验收）：</div>
    {(["web", "feishu", "learning", "wecom"] as const).map(name => {
      const svc = runtime?.services?.[name];
      return <div key={name} data-testid={`tasks-delivery-service-${name}`}>{name} · {SERVICE_STATE[svc?.state || ""] ?? "待核验"} · <span title={svc?.git_head ?? undefined}>{isFullSha(svc?.git_head) ? shortSha(svc.git_head) : "未知"}</span>{typeof svc?.pid === "number" && svc.pid > 0 ? ` · PID ${svc.pid}` : ""}</div>;
    })}
    {Array.isArray(refs?.degraded) && refs.degraded.length ? <div>差异证据不完整：{refs.degraded.join(" · ")}</div> : null}
    <div>仅展示当前观察；不代表已发布、已验收或可执行授权。</div>
  </details>;
}

export function TasksCenter({ onNavigate }: { onNavigate?: () => void } = {}) {
  const [data, setData] = useState<BoardResp | null>(null);
  const [loadErr, setLoadErr] = useState(false);
  const [authRequired, setAuthRequired] = useState(() => isAuthRequired());
  const [filter, setFilter] = useState<FilterKey>("all");
  const [detail, setDetail] = useState<DetailView>("lanes");
  const [helpLimit, setHelpLimit] = useState(PAGE_SIZE);
  const [target, setTarget] = useState<CoordinationTarget | null>(null);
  // V12-D2-04（UI-01）：接续行跳转请求 → 切到目标子视图（详情由 GoalProgress 按 id 读取）。
  // V12-C55：消费身份 "tasks-center"——模块级持久消费记录，remount 不重放（见 core/goalFocus.ts）。
  useGoalFocus("tasks-center", ()=>{setDetail("goals");setFilter("all");setHelpLimit(PAGE_SIZE);setTarget(null);});
  const currentId = useCurrentSessionId();
  const sessions = useSessions();

  const load = useCallback(() => {
    void refreshCoordinationBoard();
  }, []);

  useEffect(() => subscribeCoordinationBoard<BoardResp>((d) => {
    if (isAuthRequired()) {
      setAuthRequired(true);
      setData(null);
      return;
    }
    setAuthRequired(false);
    if (d) {
      setData(d);
      setLoadErr(false);
    } else {
      setLoadErr(true);
    }
  }, { includeDelivery: true }), []);

  // lane → 唯一绑定会话（LaneBoard 同款纪律：冲突绑定拒绝导航，绝不采用最后一条）。
  const { sessionByLane, duplicateLanes } = useMemo(() => {
    const byLane = new Map<string, { goal_id: string; session_id: string }>();
    const dup = new Set<string>();
    const list = data?.channel?.sessions;
    if (Array.isArray(list)) {
      for (const item of list) {
        if (!item || typeof item.lane_id !== "string") continue;
        if (byLane.has(item.lane_id)) {
          byLane.delete(item.lane_id);
          dup.add(item.lane_id);
        } else if (!dup.has(item.lane_id)) {
          byLane.set(item.lane_id, item);
        }
      }
    }
    return { sessionByLane: byLane, duplicateLanes: dup };
  }, [data]);

  // 帮助项索引：lane_id → 阻塞/协助原因（仅真实字段）。
  const helpByLane = useMemo(() => {
    const map = new Map<string, HelpItem[]>();
    const items = data?.channel?.help_items;
    if (Array.isArray(items)) {
      for (const h of items) {
        if (h && typeof h.lane_id === "string" && h.lane_id) {
          const group = map.get(h.lane_id);
          if (group) group.push(h);
          else map.set(h.lane_id, [h]);
        }
      }
    }
    return map;
  }, [data]);

  // Only allow navigation to a session present in the current list. Absence
  // is not proof of a foreign workspace (the list may be incomplete/stale).
  const knownSessionIds = useMemo(
    () => new Set(sessions.map((s) => s.session_id)),
    [sessions],
  );

  const lanes = useMemo(() => {
    const list = Array.isArray(data?.lanes) ? data.lanes : [];
    return list.filter((l) => l.status !== "merged" && l.status !== "closed" && l.status !== "abandoned");
  }, [data]);

  const relevantHelp = useCallback(
    (h: HelpItem): boolean =>
      (h.need === "block" || h.need === "info") &&
      (!h.to_session || h.to_session === currentId),
    [currentId],
  );
  const isMine = useCallback(
    (laneId: string): boolean => (helpByLane.get(laneId) ?? []).some(relevantHelp),
    [helpByLane, relevantHelp],
  );

  const visibleLanes = useMemo(() => {
    if (filter === "mine") return lanes.filter((l) => isMine(l.lane_id));
    if (filter === "current") {
      return lanes.filter((l) => {
        const bound = sessionByLane.get(l.lane_id);
        return bound !== undefined && bound.session_id === currentId;
      });
    }
    if (detail === "merging") return lanes.filter((l) => l.status === "merging");
    if (detail === "baseline") return lanes.filter((l) => Boolean(data?.main_head && l.base_main_sha && l.base_main_sha !== data.main_head));
    return lanes;
  }, [lanes, filter, detail, isMine, sessionByLane, currentId, data?.main_head]);

  const laneIds = useMemo(() => new Set(lanes.map((l) => l.lane_id)), [lanes]);
  const visibleHelp = useMemo(() => {
    const items = data?.channel?.help_items;
    if (!Array.isArray(items)) return [];
    return items.filter((h) => h && (detail !== "blocking" || h.need === "block"));
  }, [data, detail]);
  const selectDetail = (next: DetailView) => {
    setDetail(next);
    setFilter("all");
    setHelpLimit(PAGE_SIZE);
    setTarget(null);
  };
  const helpView = detail === "help" || detail === "blocking";
  const canAssist = (sid: string) => !loadErr && !authRequired && sessions.some((s) => s.session_id === sid && s.web_reusable !== false);

  const openSession = (sessionId: string) => {
    mainViewStore.setView("chat");
    sessionStore.setNewSessionPending(false);
    sessionStore.setCurrentSession(sessionId);
    onNavigate?.();
  };

  const openBoard = () => {
    // 打开既有协同看板（侧栏 lanes tab），不在任务中心重复看板。
    sidebarViewStore.setView("lanes");
    onNavigate?.();
  };

  // Count labels and drill-downs use the same authoritative snapshot. Zero is
  // a real count, not missing data. Decisions are not approval requests.
  const channel = data?.channel ?? null;
  const counts: Array<{ key: string; label: string; value: number; action: () => void; title?: string; selected?: boolean }> = [];
  const addCount = (key: string, label: string, value: number | undefined, next: DetailView, title?: string) => {
    if (typeof value === "number") counts.push({ key, label, value, action: () => selectDetail(next), title, selected: detail === next });
  };
  addCount("active", "活跃", channel?.lanes_available === false ? undefined : channel?.active_lanes, "lanes");
  addCount("help", "待协助", channel?.help_available === false ? undefined : channel?.pending_help, "help");
  addCount("blocking", "阻塞", channel?.help_available === false ? undefined : channel?.blocking_help, "blocking", "查看全部阻塞请求（含未关联在途 Lane）");
  addCount("merging", "合并队列", channel?.lanes_available === false ? undefined : channel?.merging_pending, "merging");
  addCount("baseline", "基线待核对", channel?.lanes_available === false ? undefined : channel?.baseline_stale, "baseline");
  if (channel?.help_available !== false && channel?.lanes_available !== false && typeof channel?.needs_decision === "number") {
    addCount("decision", "待决策", channel.needs_decision, "decision", "合并、基线及阻塞事项，不是提权审批数量");
  }

  return (
    <div className="v2-evo v2-tasks-center" data-testid="tasks-center">
      <div className="v2-evo-head">
        <span className="v2-evo-title">🤖 Super-Agent 任务中心</span>
        <button type="button" className="v2-icon-btn" title="刷新" onClick={load} data-testid="tasks-refresh">
          ⟳
        </button>
      </div>

      <div className="v2-evo-body v2-lane-board-scroll" role="region" aria-label="任务中心内容" tabIndex={0} data-testid="tasks-scroll">
        {!authRequired && loadErr ? (
          <div className="v2-sidebar-error" role="alert" data-testid="tasks-load-error">
            任务数据取数失败。
            <button type="button" className="v2-ws-session-toggle" onClick={load}>
              重试
            </button>
          </div>
        ) : null}

        {!authRequired ? <DeliveryOverview data={data} stale={loadErr} /> : null}

        <div className="v2-tasks-p1-placeholder" data-testid="tasks-p1-placeholder">
          <span>自主派工无需主统筹；智能规划需要可用 Router 模型</span>
          <small title="依赖：跨工作区 scope 热修复部署验证；服务端角色白名单与有限预算（docs/design/DESIGN-20261126-super-agent-web-product-v2.0.md §5）">
            确认任务图后后台按依赖派工；明确任务可手动编排或直接派工
          </small>
        </div>

          {currentId && canAssist(currentId) ? <button type="button" className="v2-btn ghost" data-testid="tasks-direct-dispatch" style={{minHeight:44}} onClick={()=>setTarget({sessionId:currentId,label:"向当前会话布置总体目标（直接派工）"})}>向当前会话布置目标</button> : null}

        <button type="button" className="v2-btn ghost" data-testid="tasks-planner-entry" style={{minHeight:44}} aria-pressed={detail === "planner"} onClick={()=>selectDetail("planner")}>智能目标规划</button>
        <button type="button" className="v2-btn ghost" data-testid="tasks-coordination-entry" style={{minHeight:44}} aria-pressed={detail === "coordination"} onClick={()=>selectDetail("coordination")}>协调闭环</button>
        <button type="button" className="v2-btn ghost" data-testid="tasks-goal-entry" style={{minHeight:44}} aria-pressed={detail === "goals"} onClick={() => selectDetail("goals")}>目标进度</button>

        {counts.length > 0 ? (
          <div className="v2-tasks-counts" data-testid="tasks-counts">
            {counts.map((c) => (
              <button
                key={c.key}
                type="button"
                className="v2-tasks-count"
                data-testid={`tasks-count-${c.key}`}
                title={c.title}
                onClick={c.action}
                aria-pressed={c.selected}
                aria-label={`${c.label} ${c.value}`}
                style={{ minHeight: 44, fontWeight: c.selected ? 600 : undefined }}
              >
                <strong>{c.value}</strong> {c.label}
              </button>
            ))}
          </div>
        ) : authRequired ? (
          <div style={{ opacity: 0.7, fontSize: 12, padding: "4px 6px" }} data-testid="tasks-auth-required">
            需要登录后查看（Web 认证开启时协调计数需鉴权，不误报为后端缺数据）
          </div>
        ) : !loadErr ? (
          <div style={{ opacity: 0.6, fontSize: 12, padding: "4px 6px" }} data-testid="tasks-counts-missing">
            协调计数数据不可用（后端未提供 channel 段，不当作 0）
          </div>
        ) : null}

        {data?.generated_at ? (
          <div style={{ opacity: 0.55, fontSize: 11, padding: "0 6px 4px" }} data-testid="tasks-generated-at">
            快照时间 {data.generated_at} · 协调快照可见范围
          </div>
        ) : null}
        {Array.isArray(data?.degraded) && data.degraded.length > 0 ? (
          <div className="v2-sidebar-error" role="status" data-testid="tasks-degraded">
            {data.degraded.map((reason, i) => (
              <div key={i}>{reason}</div>
            ))}
          </div>
        ) : null}

        <div className="v2-tasks-filters" role="tablist" aria-label="任务筛选" data-testid="tasks-filters">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              role="tab"
              aria-selected={!helpView && detail === "lanes" && filter === f.key}
              className={`v2-tab ${!helpView && detail === "lanes" && filter === f.key ? "active" : ""}`}
              data-testid={`tasks-filter-${f.key}`}
              onClick={() => { selectDetail("lanes"); setFilter(f.key); }}
            >
              {f.label}
            </button>
          ))}
        </div>

        {target && canAssist(target.sessionId) ? <CoordinationAction target={target} onClose={() => setTarget(null)} /> : target ? <div role="status">协调入口暂不可用，请刷新确认会话与权限。</div> : null}
        {detail === "coordination" ? (authRequired ? <p>请重新登录</p> : <CoordinationCases refreshKey={data} openSession={openSession} />) : detail === "planner" ? (authRequired ? <p>请重新登录</p> : <GoalPlanner candidates={loadErr||authRequired?[]:sessions.filter(s=>s.web_reusable!==false)} openSession={openSession} />) : detail === "goals" ? (authRequired ? <p>请重新登录</p> : <GoalProgress refreshKey={data} openSession={openSession} knownSessionIds={knownSessionIds} canAssist={canAssist} onAssist={(sessionId,label)=>setTarget({sessionId,label})} />) : detail === "decision" ? (
          <section aria-label="待决策详情" data-testid="tasks-decision-list" style={{ padding: 8 }}>
            <p>待决策由合并队列、基线差异和阻塞请求组成，不是提权审批。</p>
            {counts.filter((c) => ["merging", "baseline", "blocking"].includes(c.key)).map((c) => (
              <button key={c.key} type="button" className="v2-btn ghost" style={{ minHeight: 44, margin: 4 }} onClick={c.action}>{c.label} {c.value} · 查看详情</button>
            ))}
          </section>
        ) : helpView ? (
          <section aria-label={detail === "blocking" ? "阻塞请求列表" : "待协助列表"} data-testid="tasks-help-list">
            <div className="v2-task-meta" style={{ padding: 8, whiteSpace: "normal" }}>
              {detail === "blocking" ? "阻塞请求" : "待协助请求"} · 快照可见 {visibleHelp.length} 条
              {visibleHelp.length !== (detail === "blocking" ? channel?.blocking_help : channel?.pending_help) ? " · 列表与计数尚未对齐，请刷新核对" : ""}
            </div>
            {channel?.help_available === false || !Array.isArray(channel?.help_items) ? <div role="status">协助详情未提供，不能确认无请求。</div> : null}
            {channel?.help_available !== false && Array.isArray(channel?.help_items) && visibleHelp.length === 0 ? <div data-testid="tasks-help-empty">当前快照没有匹配的请求</div> : null}
            {helpLimit < visibleHelp.length ? <button type="button" className="v2-ws-session-toggle" data-testid="tasks-help-more" style={{ minHeight: 44 }} onClick={() => setHelpLimit((n) => n + PAGE_SIZE)}>加载更多（剩余 {visibleHelp.length - helpLimit}）</button> : null}
            {visibleHelp.slice(0, helpLimit).map((h) => (
              <div key={h.id} className="v2-task-row" data-testid="task-help-row">
                <div className="v2-task-main">
                  <span className="v2-task-title" style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>{h.topic || h.id}</span>
                  <span className="v2-task-blocked">{h.need === "block" ? "阻塞" : "待协助"}{!laneIds.has(h.lane_id) ? " · 未关联在途 Lane" : ""}{h.terminal_unconfirmed ? " · 终态待核对" : ""}</span>
                  <span className="v2-task-meta" style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>来源：{h.from_session || "未提供"} · 目标：{h.to_session || "未指定（广播）"}</span>
                  {h.goal_id ? <span className="v2-task-meta">目标 {h.goal_id}</span> : null}
                  {h.deadline ? <span className="v2-task-meta">期限 {h.deadline}</span> : null}
                  {h.since ? <span className="v2-task-meta">发起 {h.since}</span> : null}
                </div>
                <div className="v2-task-actions">
                  {([ ["来源", h.from_session], ["目标", h.to_session] ] as const).map(([label, sid]) => sid ? (
                    <button key={label} type="button" className="v2-btn ghost" style={{ minHeight: 44 }} disabled={!knownSessionIds.has(sid)} title={knownSessionIds.has(sid) ? `打开${label}会话` : "当前会话列表未确认该会话"} onClick={() => openSession(sid)}>打开{label}会话</button>
                  ) : null)}
                  {!h.terminal_unconfirmed && h.to_session && canAssist(h.to_session) ? <button type="button" className="v2-btn ghost" style={{ minHeight: 44 }} onClick={() => setTarget({ sessionId: h.to_session, label: h.topic || h.id })}>协调目标</button> : null}
                  {!h.terminal_unconfirmed && h.from_session && h.from_session !== h.to_session && canAssist(h.from_session) ? <button type="button" className="v2-btn ghost" style={{ minHeight: 44 }} onClick={() => setTarget({ sessionId: h.from_session, label: h.topic || h.id })}>协调来源</button> : null}
                </div>
              </div>
            ))}

          </section>
        ) : visibleLanes.length === 0 ? (
          <div style={{ padding: 12, fontSize: 12, opacity: 0.65 }} data-testid="tasks-empty">
            {detail === "merging" ? "当前快照没有合并中的 Lane" : detail === "baseline" ? "当前快照没有可确认的基线差异" : lanes.length === 0 ? "暂无活跃任务（快照无证据）" : "当前筛选下没有任务"}
          </div>
        ) : (
          visibleLanes.map((lane) => {
            const bound = sessionByLane.get(lane.lane_id);
            const helpItems = helpByLane.get(lane.lane_id) ?? [];
            const help = helpItems.find(relevantHelp) ?? helpItems[0];
            const boundAndKnown = bound !== undefined && knownSessionIds.has(bound.session_id);
            const boundUnconfirmed = bound !== undefined && !knownSessionIds.has(bound.session_id);
            const canOpen = bound !== undefined && !duplicateLanes.has(lane.lane_id) && boundAndKnown;
            const goalLabel = lane.goal_id || "未关联 Goal";
            return (
              <div key={lane.lane_id} className="v2-task-row" data-testid="task-row">
                <div className="v2-task-main">
                  <span className="v2-task-title" title={lane.branch}>
                    {goalLabel}
                  </span>
                  <span className="v2-task-stage" data-testid="task-stage">
                    {stageLabel(lane.status)} · {shortSha(lane.head_sha)}@{shortSha(lane.base_main_sha)}
                    {lane.base_is_broken ? " · 基线失效" : ""}
                  </span>
                  {lane.last_activity ? (
                    <span className="v2-task-meta" data-testid="task-activity">
                      更新 {lane.last_activity}
                    </span>
                  ) : null}
                  {help ? (
                    <span
                      className="v2-task-blocked"
                      data-testid="task-blocked"
                      title={(help.topic || help.id) + " · " + (help.need === "block" ? "阻塞" : "待协助")}
                    >
                      {help.need === "block" ? "⛔ 阻塞" : "❓ 待协助"}：{help.topic || help.id}
                    </span>
                  ) : null}
                  {duplicateLanes.has(lane.lane_id) ? (
                    <span className="v2-task-blocked" data-testid="task-conflict">
                      多会话绑定，需到协同看板人工处理
                    </span>
                  ) : null}
                </div>
                <div className="v2-task-actions">
                  <button
                    type="button"
                    className="v2-btn ghost"
                    data-testid="task-open-session"
                    disabled={!canOpen}
                    title={
                      duplicateLanes.has(lane.lane_id)
                        ? "多会话绑定冲突，需人工处理"
                        : boundUnconfirmed
                          ? "当前会话列表未确认该绑定（可能跨工作区），暂不开放导航"
                          : bound === undefined
                            ? "该任务未绑定会话"
                            : "打开绑定会话"
                    }
                    onClick={() => {
                      if (bound && canOpen) openSession(bound.session_id);
                    }}
                  >
                    打开会话
                  </button>
                  {bound && boundAndKnown && canAssist(bound.session_id) ? (
                    <button
                      type="button"
                      className="v2-btn ghost"
                      data-testid="task-assist"
                      onClick={() => setTarget({ sessionId: bound.session_id, label: goalLabel })}
                    >
                      协助
                    </button>
                  ) : null}
                </div>
              </div>
            );
          })
        )}

        <button type="button" className="v2-ws-session-toggle" data-testid="tasks-open-board" onClick={openBoard}>
          打开协同看板（完整 lanes/overlaps）
        </button>
      </div>
    </div>
  );
}
