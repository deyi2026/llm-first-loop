import { useEffect, useState } from "react";
import { api, fetchRead } from "../../core/api";

const endpoint = "/api/v1/chat/autonomy";
const labels: Record<string, string> = {
  active: "已授权", running: "执行中", queued: "已排队", waiting: "等待中",
  paused: "已暂停", revoked: "已撤销", completed: "目标已完成",
  blocked: "目标已阻塞", expired: "已过期", exhausted: "额度已用尽", stalled: "无进展已停止", inactive: "目标已切换",
};
const reasons: Record<string, string> = {
  event_pending: "审批已通过，等待专用队列接续",
  approval: "等待审批，批准后由审批队列接续", review: "等待审查结束，随后复核结果",
  ci: "已提交检查，正在等待 CI 回执。", job: "等待后台任务结束", event_queued: "专用接续已入队",
  unverified: "后台任务状态待核实", dependency: "等待可执行任务或依赖解除",
  user_pause: "恢复后重新检查原交接", goal_changed: "原目标已结束或代次已变化",
  recheck: "交接待复查", held: "请查看队列中的交接限制",
};
interface Envelope {
  envelope_id: string; status: string; expires_at?: string; reason?: string;
  capabilities?: Record<string, unknown>; excludes?: string[]; capabilities_sha256?: string;
}
interface Row {
  state: string; reason: string; goal_id: string; goal_generation?: string; mandate_id: string; revision: number;
  runs_used: number; max_runs: number; recheck_at: number; controllable: boolean;
  no_progress_streak: number; no_progress_limit: number; expires_at: number;
  notice_code?: string; notice?: string; delivery_authorizations?: Envelope[];
}

export function AutonomyStatus({ sessionId, running }: { sessionId: string; running: boolean }) {
  const [row, setRow] = useState<Row | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    if (busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      if (document.hidden) {
        timer = setTimeout(read, 15000);
        return;
      }
      const result = await fetchRead<{ autonomy: Row | null }>(
        endpoint + "?session_id=" + encodeURIComponent(sessionId), { signal: controller.signal }
      );
      if (controller.signal.aborted) return;
      if (result.status === 200 && result.data && "autonomy" in result.data) {
        setRow(result.data.autonomy);
        setUnavailable(false);
      } else {
        setUnavailable(result.status !== 404 && result.status !== 409);
        setRow(null);
      }
      timer = setTimeout(read, result.data?.autonomy?.controllable ? 15000 : 60000);
    };
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [sessionId, running, busy, refresh]);

  async function control(action: "pause" | "resume" | "revoke") {
    if (!row || busy || !row.controllable) return;
    if (action === "revoke" && !window.confirm("撤销后需要重新授权。确定撤销后续自主接续吗？")) return;
    setBusy(true);
    setError("");
    const response = await api<{ ok: boolean }>(endpoint, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, mandate_id: row.mandate_id, revision: row.revision, action }),
    });
    if (response.status !== 200 || !response.data?.ok) {
      setError(response.status === 409 ? "状态已变化，正在重新核对" : "操作未确认，请核对最新状态");
    }
    setBusy(false);
  }

  async function envelopeControl(e: Envelope, action: "approve" | "deny" | "revoke") {
    if (busy) return;
    if (action === "approve") {
      const scope = JSON.stringify(e.capabilities ?? {});
      if (!window.confirm(
        "请确认授权范围（仅本次请求，批准后有效期内免逐动作确认）：\n" + scope
        + "\n到期：" + (e.expires_at || "未知")
        + "\n排除项：" + ((e.excludes ?? []).join(", ") || "无")
        + "\n范围哈希：" + (e.capabilities_sha256 || "未提供")
        + "\n确定批准一次吗？"
      )) return;
    }
    if (action === "revoke" && !window.confirm("撤销后需要重新申请授权包。确定撤销吗？")) return;
    setBusy(true);
    setError("");
    const response = await api<{ ok: boolean }>("/api/v1/chat/delivery-authorization", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId, request_id: e.envelope_id, action,
        ...(action === "approve" && e.capabilities_sha256 ? { capabilities_sha256: e.capabilities_sha256 } : {}),
      }),
    });
    if (response.status !== 200 || !response.data?.ok) {
      setError(response.status === 409 ? "授权状态已变化，正在重新核对" : "授权操作未确认，请核对最新状态");
    }
    setBusy(false);
    setRefresh(n => n + 1);
  }
  if (unavailable) return <div role="status">自主运行状态暂不可用 <button onClick={() => setRefresh(n => n + 1)}>重试</button></div>;
  if (!row) return null;
  const paused = row.state === "paused";
  return (
    <section aria-label="自主运行" style={{ padding: "6px 14px", fontSize: 13, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
      <strong aria-live="polite">自主运行 · {labels[row.state] ?? "状态待核实"}</strong>
      <span>接续 {row.runs_used}/{row.max_runs}</span>
      <span>{row.notice || (reasons[row.reason] ?? (row.state === "active" ? "等待有效交接，定期复查" : ""))}</span>
      {row.recheck_at > 0 && <time>复查时间 {new Date(row.recheck_at * 1000).toLocaleString()}</time>}
      <details>
        <summary>授权详情</summary>
        {row.goal_id} · {row.mandate_id} · 无进展 {row.no_progress_streak}/{row.no_progress_limit}
        <br />到期 {new Date(row.expires_at * 1000).toLocaleString()}
        <br />仅控制后续自主接续。当前执行和独立审批、CI 通知不受影响。
      </details>
      {row.delivery_authorizations && row.delivery_authorizations.some(e => e.status === "requested" || e.status === "active") && (
        <div style={{ width: "100%" }}>
          {row.delivery_authorizations.filter(e => e.status === "requested" || e.status === "active").slice(-3).map(e => (
            <span key={e.envelope_id} style={{ display: "inline-block", marginRight: 8 }}>
              授权包 {e.status === "requested" ? "待批准" : "已生效"} {Object.keys(e.capabilities ?? {}).join(",")}
              <details>
                <summary>查看授权范围（能力/排除项/期限/哈希）</summary>
                <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0", maxWidth: 560 }}>
                  {JSON.stringify({
                    capabilities: e.capabilities ?? {},
                    excludes: e.excludes ?? [],
                    expires_at: e.expires_at ?? "",
                    capabilities_sha256: e.capabilities_sha256 ?? "",
                  }, null, 2)}
                </pre>
              </details>
              {e.status === "requested" && <>
                <button disabled={busy} onClick={() => void envelopeControl(e, "approve")}>批准一次授权</button>
                <button disabled={busy} onClick={() => void envelopeControl(e, "deny")}>拒绝</button>
              </>}
              {e.status === "active" && (
                <button disabled={busy} onClick={() => void envelopeControl(e, "revoke")}>撤销授权包</button>
              )}
            </span>
          ))}
        </div>
      )}
      {row.controllable && <>
        <button disabled={busy} onClick={() => void control(paused ? "resume" : "pause")}>{paused ? "恢复接续" : "暂停接续"}</button>
        <button disabled={busy} onClick={() => void control("revoke")}>撤销授权</button>
      </>}
      {error && <span role="alert">{error}</span>}
    </section>
  );
}
