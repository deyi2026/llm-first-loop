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
import { isAuthRequired } from "../../core/authSession";
import { CoordinationAction, type CoordinationTarget } from "../sidebar/CoordinationAction";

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
  since: string;
}

interface ChannelBlock {
  active_lanes?: number;
  pending_help?: number;
  blocking_help?: number;
  needs_decision?: number;
  merging_pending?: number;
  sessions?: Array<{ lane_id: string; goal_id: string; session_id: string }>;
  help_items?: HelpItem[];
}

interface BoardResp {
  generated_at?: string;
  main_head?: string;
  lanes?: LaneRow[];
  degraded?: string[];
  channel?: ChannelBlock | null;
}

type FilterKey = "all" | "mine" | "current";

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

export function TasksCenter({ onNavigate }: { onNavigate?: () => void } = {}) {
  const [data, setData] = useState<BoardResp | null>(null);
  const [loadErr, setLoadErr] = useState(false);
  const [authRequired, setAuthRequired] = useState(() => isAuthRequired());
  const [filter, setFilter] = useState<FilterKey>("all");
  const [target, setTarget] = useState<CoordinationTarget | null>(null);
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
  }), []);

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
    return lanes;
  }, [lanes, filter, isMine, sessionByLane, currentId]);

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

  // 五类计数：仅渲染有真实字段来源的项（undefined = 后端未提供，不显示 0）。
  const channel = data?.channel ?? null;
  const counts: Array<{ key: string; label: string; value: number; action?: () => void; title?: string }> = [];
  if (typeof channel?.active_lanes === "number" && channel.active_lanes > 0) {
    counts.push({ key: "active", label: "活跃", value: channel.active_lanes });
  }
  if (typeof channel?.pending_help === "number" && channel.pending_help > 0) {
    counts.push({ key: "help", label: "待协助", value: channel.pending_help });
  }
  if (typeof channel?.blocking_help === "number" && channel.blocking_help > 0) {
    counts.push({
      key: "blocking",
      label: "阻塞",
      value: channel.blocking_help,
      title: "需要人工答复的协助请求",
    });
  }
  if (typeof channel?.merging_pending === "number" && channel.merging_pending > 0) {
    counts.push({ key: "merging", label: "合并队列", value: channel.merging_pending });
  }
  if (typeof channel?.needs_decision === "number" && channel.needs_decision > 0) {
    counts.push({
      key: "decision",
      label: "待审批",
      value: channel.needs_decision,
      action: openBoard,
      title: "打开协同看板查看待决策项",
    });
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

        <div className="v2-tasks-p1-placeholder" data-testid="tasks-p1-placeholder">
          <span>智能派单（短 Router）能力未就绪</span>
          <small title="依赖：跨工作区 scope 热修复部署验证；服务端角色白名单与有限预算（docs/design/DESIGN-20261126-super-agent-web-product-v2.0.md §5）">
            依赖 scope 热修复部署 + 服务端角色白名单；总体任务请先在对应会话直接布置
          </small>
        </div>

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
                disabled={!c.action}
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
              aria-selected={filter === f.key}
              className={`v2-tab ${filter === f.key ? "active" : ""}`}
              data-testid={`tasks-filter-${f.key}`}
              onClick={() => setFilter(f.key)}
            >
              {f.label}
            </button>
          ))}
        </div>

        {target ? <CoordinationAction target={target} onClose={() => setTarget(null)} /> : null}
        {visibleLanes.length === 0 ? (
          <div style={{ padding: 12, fontSize: 12, opacity: 0.65 }} data-testid="tasks-empty">
            {lanes.length === 0 ? "暂无活跃任务（快照无证据）" : "当前筛选下没有任务"}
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
                  {bound && boundAndKnown ? (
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
