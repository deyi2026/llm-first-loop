// Web V2：侧边栏（会话列表：搜索/置顶/删除/分支/新会话；来源通道标签；激活态）
// 阶段 3：管理交互（pin/delete 两步确认/fork）——删除与分支后自动刷新并切换。

import { useEffect, useRef, useState } from "react";
import { channelLabel, archiveSession, deleteSession, fetchAgentsTree, fetchSessionsResult, forkSession, prepareSessionHandoff, setSessionPin, type SessionMeta } from "../../core/api";
import { refreshSessionsAndCurrent } from "../../core/events";
import { useCapabilities } from "../../core/capabilities";
import {
  learningPageStore,
  mainViewStore,
  sessionStore,
  sidebarViewStore,
  useCurrentSessionId,
  useLearningPage,
  useMainView,
  useSessions,
  useSidebarView,
  type SidebarView,
} from "../../core/stores";
import { conversationStore, prefillHandoffComposer } from "../../core/conversation";
import { loadHistory } from "../../core/conversation";
import { WorkspaceGroups, formatRelative } from "./WorkspaceGroups";
import { FileTree } from "./FileTree";
import { EvolutionPanel } from "./EvolutionPanel";
import { InterjectMetricsPanel } from "./InterjectMetricsPanel";
import { EscalationPanel, EscalationWatcher } from "./EscalationCenter";
import { LaneBoard } from "./LaneBoard";
import { CoordinationChannel } from "./CoordinationChannel";
import { RuntimeConvergenceAlertSubscriber } from "./RuntimeConvergenceStrip";
import { zh } from "../../i18n/zh";

// 第 7 tab「协同」view 值，已并入 stores.SidebarView 联合（stores.ts:8）。
const LANES_VIEW: SidebarView = "lanes";

export function Sidebar({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const caps = useCapabilities();
  const sessions = useSessions();
  const currentId = useCurrentSessionId();
  const mainView = useMainView();
  const learningPage = useLearningPage();
  const [query, setQuery] = useState("");
  const [visibleRootLimit, setVisibleRootLimit] = useState(48);
  const [sessionListStatus, setSessionListStatus] = useState<"loading" | "ready" | "error">("loading");
  const sessionListLoadEpoch = useRef(0);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [actionError, setActionError] = useState("");
  // 侧栏视图也可由顶栏真实导航动作驱动。
  const view = useSidebarView();
  // 2026-08-21: 归档文件夹——旧会话收拢防误操作（fetchSessions(true) 含归档）
  const [archived, setArchived] = useState<SessionMeta[]>([]);
  const [archivedError, setArchivedError] = useState("");
  useEffect(() => {
    if (view !== "archived") return;
    let active = true;
    setArchivedError("");
    void fetchSessionsResult(true).then((result) => {
      if (!active) return;
      if (!result.ok) {
        setArchivedError("归档列表加载失败；已保留上次结果，请重试。");
        return;
      }
      setArchived(result.sessions.filter((s) => s.status === "archived"));
    });
    return () => {
      active = false;
    };
  }, [view]);
  // 对齐 DSH 会话树：parent_id 映射（fetchAgentsTree 合并——会话树状层级）
  const [parentMap, setParentMap] = useState<Map<string, string | null>>(new Map());
  // 会话树：展开的父会话集合（默认折叠——每个主会话可展开子代理区域）
  const [expandedSessions, setExpandedSessions] = useState<Set<string>>(new Set());

  useEffect(() => {
    void fetchAgentsTree().then(setParentMap);
  }, []);

  // Deep-linked or newly selected child sessions must not disappear inside a
  // collapsed parent when the async agent tree finishes loading.
  useEffect(() => {
    if (!currentId) return;
    const ancestors = new Set<string>();
    const visited = new Set([currentId]);
    let parent = parentMap.get(currentId);
    while (parent && !visited.has(parent)) {
      ancestors.add(parent);
      visited.add(parent);
      parent = parentMap.get(parent);
    }
    if (ancestors.size === 0) return;
    setExpandedSessions((prev) => {
      if ([...ancestors].every((id) => prev.has(id))) return prev;
      return new Set([...prev, ...ancestors]);
    });
  }, [currentId, parentMap]);

  const reloadSessionIndex = () => {
    const epoch = ++sessionListLoadEpoch.current;
    setSessionListStatus("loading");
    void refreshSessionsAndCurrent().then((ok) => {
      if (epoch === sessionListLoadEpoch.current) setSessionListStatus(ok ? "ready" : "error");
    }).catch(() => {
      if (epoch === sessionListLoadEpoch.current) setSessionListStatus("error");
    });
  };

  useEffect(() => {
    reloadSessionIndex();
    return () => { ++sessionListLoadEpoch.current; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const filtered = sessions.filter((s) => {
    if (!query) return true;
    const q = query.toLowerCase();
    return (
      (s.title || "").toLowerCase().includes(q) ||
      (s.last_message_preview || "").toLowerCase().includes(q) ||
      s.session_id.toLowerCase().includes(q)
    );
  });

  // 列表显示分块只控制 DOM，不删历史/不裁剪搜索数据。
  // 输入新查询时从首块开始，避免上次已展开的大列表继续占用首屏。
  useEffect(() => {
    setVisibleRootLimit(48);
  }, [query]);

  const handleNew = () => {
    if (busyAction) return;
    setActionError("");
    mainViewStore.setView("chat");
    onNavigate?.();
    sessionStore.setCurrentSession("");
    sessionStore.setNewSessionPending(true);  // 2026-08-18 修复跳回旧会话
    conversationStore.setState({
      messages: [],
      hasMoreHistory: false,
      loadedHistoryCount: 0,
      streamStartedAt: null,
    });
    // 2026-08-19: 清草稿防 Composer 草稿恢复 effect 回填旧输入
    localStorage.removeItem("lfl-draft-new");
  };

  const beginAction = (key: string): boolean => {
    if (busyAction) return false;
    setBusyAction(key);
    setActionError("");
    return true;
  };

  const finishAction = () => setBusyAction(null);

  const handlePin = async (sid: string, pinned: boolean) => {
    if (!beginAction(`pin:${sid}`)) return;
    const ok = await setSessionPin(sid, pinned);
    if (ok) await refreshSessionsAndCurrent();
    else setActionError("置顶状态更新失败；会话未修改，请重试。");
    finishAction();
  };

  const handleArchive = async (sid: string, archivedValue: boolean) => {
    if (!beginAction(`archive:${sid}`)) return;
    const ok = await archiveSession(sid, archivedValue);
    if (ok) {
      if (archivedValue) await refreshSessionsAndCurrent();
      else setArchived((prev) => prev.filter((item) => item.session_id !== sid));
    } else {
      setActionError(archivedValue ? "归档失败；会话未修改，请重试。" : "恢复会话失败，请重试。");
    }
    finishAction();
  };

  const handleDelete = async (sid: string) => {
    if (busyAction) return;
    if (confirmDelete !== sid) {
      setConfirmDelete(sid); // 两步确认：再次点击才执行
      setActionError("");
      window.setTimeout(() => setConfirmDelete((v) => (v === sid ? null : v)), 3000);
      return;
    }
    if (!beginAction(`delete:${sid}`)) return;
    setConfirmDelete(null);
    const ok = await deleteSession(sid);
    if (!ok) {
      setActionError("删除失败；原会话仍保留，请重试。");
      finishAction();
      return;
    }
    if (currentId === sid) {
      mainViewStore.setView("chat");
      sessionStore.setCurrentSession("");
      conversationStore.setState({
        messages: [],
        hasMoreHistory: false,
        loadedHistoryCount: 0,
        streamStartedAt: null,
      });
    }
    await refreshSessionsAndCurrent();
    finishAction();
  };

  const handleHandoff = async (sid: string) => {
    if (!beginAction(`handoff:${sid}`)) return;
    const report = await prepareSessionHandoff(sid);
    if (!report?.new_session_id || !report.continuation_prompt) {
      setActionError("轻量交接失败；原会话未修改，请重试。");
      finishAction();
      return;
    }
    mainViewStore.setView("chat");
    sessionStore.setNewSessionPending(false);
    sessionStore.setCurrentSession(report.new_session_id);
    // Historical facts are handed off as an editable human draft, never auto-run
    // while the old session may have unsettled external side effects.
    prefillHandoffComposer(report.new_session_id, report.continuation_prompt);
    onNavigate?.();
    await refreshSessionsAndCurrent();
    await loadHistory(report.new_session_id);
    finishAction();
  };

  const handleFork = async (sid: string) => {
    if (!beginAction(`fork:${sid}`)) return;
    const report = await forkSession(sid);
    if (!report?.new_session_id) {
      setActionError("创建分支失败；原会话未修改，请重试。");
      finishAction();
      return;
    }
    mainViewStore.setView("chat");
    sessionStore.setCurrentSession(report.new_session_id);
    onNavigate?.();
    await refreshSessionsAndCurrent();
    await loadHistory(report.new_session_id);
    finishAction();
  };

  if (collapsed) {
    return (
      <aside className="v2-sidebar collapsed" data-testid="sidebar">
        <div className="v2-brand">
          <span className="v2-brand-logo">L</span>
        </div>
      </aside>
    );
  }

  return (
    <aside className="v2-sidebar" data-testid="sidebar">
      <div className="v2-brand">
        <span className="v2-brand-logo">L</span>
        <span>{zh.brand}</span>
        <span style={{ color: "var(--dsw-alias-label-tertiary)", fontWeight: 400, fontSize: 12 }}>
          {zh.brandSub}
        </span>
      </div>
      <button type="button" className="v2-new-session" data-testid="new-session" onClick={handleNew} disabled={Boolean(busyAction)}>
        ＋ {zh.newSession}
      </button>
      <div className="v2-sidebar-tabs">
        <button
          type="button"
          className={`v2-tab ${view === "sessions" ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView("sessions")}
          data-testid="tab-sessions"
        >
          💬 {zh.sessions}
        </button>
        {caps.fsTree ? (
          <button
            type="button"
            className={`v2-tab ${view === "files" ? "active" : ""}`}
            onClick={() => sidebarViewStore.setView("files")}
            data-testid="tab-files"
          >
            📁 {zh.fileTree}
          </button>
        ) : null}
        <button
          type="button"
          className={`v2-tab ${view === "evo" ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView("evo")}
          data-testid="tab-evo"
        >
          📋 {zh.evolutionShort}
        </button>
        <button
          type="button"
          className={`v2-tab ${view === "esc" ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView("esc")}
          data-testid="tab-esc"
        >
          🔓 {zh.escalationShort}
        </button>
        <button
          type="button"
          className={`v2-tab ${view === "archived" ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView("archived")}
          data-testid="tab-archived"
        >
          🗄 归档
        </button>
        <button
          type="button"
          className={`v2-tab ${view === "metrics" ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView("metrics")}
          data-testid="tab-metrics"
        >
          📊 时延
        </button>
        <button
          type="button"
          className={`v2-tab ${view === LANES_VIEW ? "active" : ""}`}
          onClick={() => sidebarViewStore.setView(LANES_VIEW)}
          data-testid="tab-lanes"
        >
          🛤 协同
        </button>
      </div>
      {actionError ? (
        <div className="v2-sidebar-error" role="status" data-testid="sidebar-action-error">
          {actionError}
        </div>
      ) : null}
      {view === "files" && caps.fsTree ? (
        <FileTree sessionId={currentId ?? ""} />
      ) : view === "evo" ? (
        <EvolutionPanel />
      ) : view === "esc" ? (
        <EscalationPanel onNavigate={onNavigate} />
      ) : view === "metrics" ? (
        <InterjectMetricsPanel sessionId={currentId ?? ""} />
      ) : view === LANES_VIEW ? (
        <LaneBoard onNavigate={onNavigate} />
      ) : view === "archived" ? (
        <div className="v2-archived-list" data-testid="archived-list">
          {archivedError ? (
            <div className="v2-sidebar-error" role="alert" data-testid="archived-load-error">
              {archivedError}
            </div>
          ) : null}
          {archived.length === 0 ? (
            <div style={{ padding: 12, fontSize: 12, color: "var(--dsw-alias-label-tertiary)" }}>
              （归档文件夹为空）
            </div>
          ) : (
            archived.map((s) => (
              <div key={s.session_id} className="v2-session-row" data-testid="archived-item">
                <button
                  type="button"
                  className="v2-session-item"
                  onClick={() => {
                    mainViewStore.setView("chat");
                    sessionStore.setCurrentSession(s.session_id);
                    onNavigate?.();
                  }}
                >
                  <span className="v2-session-title">🗄 {s.title || "未命名"}</span>
                  <span className="v2-session-preview">
                    {s.last_message_preview || "（空会话）"}
                    {s.updated_at ? ` · ${formatRelative(s.updated_at)}` : ""}
                  </span>
                  <span className="v2-session-count">{s.message_count} 条 · 已归档</span>
                </button>
                <div className="v2-session-actions">
                  {caps.archive ? (
                    <button
                      type="button"
                      className="v2-icon-btn"
                      title="恢复为活跃会话"
                      disabled={Boolean(busyAction)}
                      onClick={() => void handleArchive(s.session_id, false)}
                    >
                      ↪
                    </button>
                  ) : null}
                </div>
              </div>
            ))
          )}
        </div>
      ) : (
      <>
      <input
        className="v2-session-search"
        type="text"
        placeholder={zh.searchPlaceholder}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        aria-label={zh.searchPlaceholder}
      />
      <WorkspaceGroups
        activeSessionId={currentId ?? undefined}
        onOpenOtherSession={(_wsId, sid) => {
          // 工作区已由 WorkspaceGroups 切换；打开会话（Conversation 随 currentId 加载历史）
          mainViewStore.setView("chat");
          sessionStore.setCurrentSession(sid);
          onNavigate?.();
          void refreshSessionsAndCurrent();
        }}
        onWorkspaceChanged={() => {
          // 新工作区无旧会话上下文：清空当前会话与对话区（对齐 handleNew）
          mainViewStore.setView("chat");
          sessionStore.setCurrentSession("");
          onNavigate?.();
          conversationStore.setState({ messages: [], hasMoreHistory: false, loadedHistoryCount: 0 });
          void refreshSessionsAndCurrent();
        }}
      >
        <div className="v2-session-list" data-testid="session-list">
          {(() => {
            // 会话树：按 parent_id 分组（根平铺 + 子代理缩进挂载）
            const ids = new Set(filtered.map((s) => s.session_id));
            const childrenMap = new Map<string, SessionMeta[]>();
            const roots: SessionMeta[] = [];
            for (const s of filtered) {
              // Search results are flat: a matching child must remain visible
              // even when its parent also matches and is collapsed.
              const p = query ? undefined : parentMap.get(s.session_id);
              if (p && p !== s.session_id && ids.has(p)) {
                const arr = childrenMap.get(p) ?? [];
                arr.push(s);
                childrenMap.set(p, arr);
              } else {
                roots.push(s);
              }
            }
            const renderRow = (s: SessionMeta, depth: number): React.ReactElement => {
              const kids = childrenMap.get(s.session_id) ?? [];
              const isExpanded = expandedSessions.has(s.session_id);
              return (
              <div key={s.session_id}>
                <div
                  className={`v2-session-item-wrap ${s.session_id === currentId ? "active" : ""}`}
                  data-testid="session-item"
                  style={{ paddingLeft: depth > 0 ? 22 : 0 }}
                >
                  {depth > 0 && <span className="v2-tree-branch" aria-hidden />}
                  {depth === 0 && kids.length > 0 && (
                    <button
                      type="button"
                      className="v2-session-arrow"
                      title={isExpanded ? "折叠" : "展开"}
                      onClick={(e) => {
                        e.stopPropagation();
                        setExpandedSessions((prev) => {
                          const n = new Set(prev);
                          if (n.has(s.session_id)) n.delete(s.session_id);
                          else n.add(s.session_id);
                          return n;
                        });
                      }}
                    >
                      {isExpanded ? "▼" : "▶"}
                    </button>
                  )}
                  {depth === 0 && kids.length === 0 ? (
                    <span className="v2-session-arrow placeholder" aria-hidden="true" />
                  ) : null}
                  <button
                    type="button"
                    className="v2-session-item"
                    onClick={() => {
                      mainViewStore.setView("chat");
                      sessionStore.setCurrentSession(s.session_id);
                      onNavigate?.();
                    }}
                  >
                    <span className="v2-session-title">
                      {s.pinned ? "📌 " : ""}
                      {depth > 0 ? "└ " : ""}
                      {s.title || "未命名"}
                    </span>
                    <span className="v2-session-preview">
                      {s.last_message_preview || "（空会话）"}
                      {s.updated_at ? ` · ${formatRelative(s.updated_at)}` : ""}
                    </span>
                    <span className="v2-session-meta-row">
                      <span className="v2-channel-tag" title="会话来源；可跨端继续同一上下文">
                        {channelLabel(s.channel, s.origin_channel)}
                      </span>
                      {s.session_id.startsWith("subagent_") && (
                        <span className="v2-channel-tag subagent">{zh.subagentTag}</span>
                      )}
                      <span className="v2-session-count">{s.message_count} 条</span>
                    </span>
                  </button>
                  <div className="v2-session-actions" data-testid="session-actions">
                    {caps.pin ? (
                      <button
                        type="button"
                        className="v2-icon-btn"
                        title={s.pinned ? "取消置顶" : "置顶"}
                        disabled={Boolean(busyAction)}
                        onClick={() => void handlePin(s.session_id, !s.pinned)}
                      >
                        📌
                      </button>
                    ) : null}
                    {caps.handoff ? (
                      <button
                        type="button"
                        className="v2-icon-btn"
                        title="轻量交接到新会话（不复制历史）"
                        disabled={Boolean(busyAction)}
                        onClick={() => void handleHandoff(s.session_id)}
                      >
                        ↗
                      </button>
                    ) : null}
                    {caps.fork ? (
                      <button
                        type="button"
                        className="v2-icon-btn"
                        title="在新会话中分支"
                        disabled={Boolean(busyAction)}
                        onClick={() => void handleFork(s.session_id)}
                      >
                        ⑂
                      </button>
                    ) : null}
                    {caps.archive ? (
                      <button
                        type="button"
                        className="v2-icon-btn"
                        title="归档到归档文件夹（防误操作）"
                        disabled={Boolean(busyAction)}
                        onClick={() => void handleArchive(s.session_id, true)}
                      >
                        📁
                      </button>
                    ) : null}
                    {caps.delete ? (
                      <button
                        type="button"
                        className={`v2-icon-btn danger ${confirmDelete === s.session_id ? "confirming" : ""}`}
                        title={confirmDelete === s.session_id ? "再次点击确认删除" : "删除会话"}
                        disabled={Boolean(busyAction)}
                        onClick={() => void handleDelete(s.session_id)}
                      >
                        {confirmDelete === s.session_id ? "确认?" : "🗑"}
                      </button>
                    ) : null}
                  </div>
                </div>
                {isExpanded && kids.map((c) => renderRow(c, depth + 1))}
              </div>
              );
            };
            const visibleRoots = roots.slice(0, visibleRootLimit);
            // 正在查看的会话即使排在第 100+ 条，也必须仍然能够被定位。
            // 若当前会话是子 Agent，保留其父会话的入口。
            const seen = new Set<string>();
            let activeRootId = currentId ?? "";
            while (activeRootId && !seen.has(activeRootId)) {
              seen.add(activeRootId);
              const parent = parentMap.get(activeRootId);
              if (!parent || !ids.has(parent) || parent === activeRootId) break;
              activeRootId = parent;
            }
            const activeRoot = roots.find((s) => s.session_id === activeRootId);
            if (activeRoot && !visibleRoots.some((s) => s.session_id === activeRoot.session_id)) {
              visibleRoots.unshift(activeRoot);
            }
            return (
              <>
                {visibleRoots.map((s) => renderRow(s, 0))}
                {roots.length > visibleRootLimit ? (
                  <button
                    type="button"
                    className="v2-session-show-more"
                    data-testid="session-show-more"
                    onClick={() => setVisibleRootLimit((n) => n + 48)}
                  >
                    显示更多会话（{Math.min(visibleRootLimit, roots.length)}/{roots.length}）
                  </button>
                ) : null}
              </>
            );
          })()}
          {filtered.length === 0 && (
            <div style={{ padding: 12, fontSize: 12, color: "var(--dsw-alias-label-tertiary)" }}>
              {sessionListStatus === "loading" ? (
                <span role="status" data-testid="sessions-loading">正在加载会话列表…</span>
              ) : sessionListStatus === "error" ? (
                <div data-testid="sessions-load-error" role="alert">
                  会话列表加载失败，无法确认是否为空。
                  <button type="button" className="v2-ws-session-toggle" onClick={reloadSessionIndex}>
                    重试加载会话
                  </button>
                </div>
              ) : query ? "无匹配会话" : "暂无会话"}
            </div>
          )}
        </div>
      </WorkspaceGroups>
      </>
      )}
      {/* 总协调通道栏（常驻条，非 tab）：会话优先——列表区之下、footer 之上（功能保留） */}
      <CoordinationChannel collapsed={collapsed} onNavigate={onNavigate} />
      {/* 运行信息收纳（侧栏轻量化）：左栏不再常驻显示运行版本 gen/SHA/CLI 详情；
          仅未知/陈旧/异常时显示紧凑可点击提示（复用共享协调快照，不新增轮询），
          完整信息（四服务工件匹配、CLI 登记进程）在「服务身份」页。 */}
      {!collapsed ? (
        <RuntimeConvergenceAlertSubscriber
          onOpenServices={() => {
            mainViewStore.setView("services");
            onNavigate?.();
          }}
        />
      ) : null}
      {/* 低频入口压缩为紧凑工具区（知识管理/学习通道/服务身份） */}
      {!collapsed ? (
        <div className="v2-sidebar-tools" data-testid="sidebar-tools">
          <button
            type="button"
            className={`v2-tool-entry ${mainView === "learning" && learningPage === "knowledge" ? "active" : ""}`}
            data-testid="knowledge-entry"
            onClick={() => {
              mainViewStore.setView("learning");
              learningPageStore.setPage("knowledge");
              onNavigate?.();
            }}
          >
            📚 知识
          </button>
          <button
            type="button"
            className={`v2-tool-entry ${mainView === "learning" && learningPage === "learning" ? "active" : ""}`}
            data-testid="learning-entry"
            onClick={() => {
              mainViewStore.setView("learning");
              learningPageStore.setPage("learning");
              onNavigate?.();
            }}
          >
            🧠 学习
          </button>
          <button
            type="button"
            className={`v2-tool-entry ${mainView === "services" ? "active" : ""}`}
            data-testid="services-entry"
            onClick={() => {
              mainViewStore.setView("services");
              onNavigate?.();
            }}
          >
            🛠 服务
          </button>
          <button
            type="button"
            className={`v2-tool-entry ${mainView === "tasks" ? "active" : ""}`}
            data-testid="sa-entry"
            aria-label="任务"
            title="任务中心"
            onClick={() => {
              mainViewStore.setView("tasks");
              onNavigate?.();
            }}
          >
            🤖 任务
          </button>
        </div>
      ) : null}
      <div className="v2-sidebar-footer">
        <span>{zh.sessionCount.replace("{n}", String(sessions.length))}</span>
      </div>
      <EscalationWatcher onNavigate={onNavigate} />
    </aside>
  );
}
