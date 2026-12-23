import { useEffect, useRef, useState } from "react";
import { enqueueQueueMessage, fetchStreamStatus, interjectQueueItem, type StreamStatus } from "../../core/chat";
import { refreshQueue } from "../../core/conversation";
import { sessionStore, useSessions } from "../../core/stores";
import { api, fetchRead } from "../../core/api";

export type CoordinationTarget = { sessionId: string; label: string };

/** Explicit human delivery to an exact target. The existing durable queue owns
 * dispatch/recovery; the sidebar never starts a second runner or writes history. */
export function CoordinationAction({ target, onClose }: { target: CoordinationTarget; onClose: () => void }) {
  const session = useSessions().find((s) => s.session_id === target.sessionId);
  const [message, setMessage] = useState("");
  const [status, setStatus] = useState<StreamStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState(false);
  const sending = useRef(false);
  const pendingCase = useRef<{id:string;sid:string;message:string}|null>(null);
  const [caseRefresh,setCaseRefresh] = useState(0);
  const sectionRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    const refresh = () => {
      if (document.hidden || inFlight) return;
      inFlight = true;
      void fetchStreamStatus(target.sessionId).then((next) => {
        if (active) setStatus(next);
      }).finally(() => { inFlight = false; });
    };
    sectionRef.current?.scrollIntoView?.({ block: "nearest" });
    refresh();
    const timer = window.setInterval(refresh, 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [target.sessionId]);

  const generation = status?.running ? status.run_generation : undefined;
  const allowed = session?.web_reusable !== false;
  const send = async (urgent: boolean) => {
    const text = message.trim();
    const clickedGeneration = generation;
    if (!allowed || !text || sending.current || (urgent && !clickedGeneration)) return;
    sending.current = true;
    setBusy(true);
    setNotice("");
    setError(false);
    try {
      // Ordinary coordination is durable and followed by the server. Urgent
      // interjection remains the explicit, existing live-run path.
      if (!urgent) {
        const pending = pendingCase.current;
        if (pending && (pending.sid !== target.sessionId || pending.message !== text)) {
          setError(true); setNotice("上次提交结果未确认，请恢复原指令并重试同一事项。"); return;
        }
        const id = pending?.id || Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("");
        pendingCase.current = {id,sid:target.sessionId,message:text};
        const r = await api<CoordinationCase & {detail?:string}>("/api/v1/task-center/coordination",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({case_id:id,session_id:target.sessionId,message:text})});
        if (r.status !== 200 || r.data.case_id !== id) {
          setError(true); setNotice(r.data.detail || "协调登记未确认，请重试同一事项。"); return;
        }
        pendingCase.current=null; setMessage(""); setCaseRefresh(n=>n+1);
        setNotice("已登记闭环协调事项 · " + id + "；后台核验模型反馈及终态，未落实时自动跟进。");
        return;
      }
      // Never copy the currently displayed session's model/effort/attachments.
      const queued = await enqueueQueueMessage(target.sessionId, text, [], null, null, null);
      if (!queued.ok || !queued.queue_id) {
        setError(true);
        setNotice(queued.detail || "未确认入队；请先检查目标会话队列，避免重复提交。");
        return;
      }
      setMessage(""); // Durable receipt exists; never re-submit on an interject failure.
      const receipt = "队列 " + queued.queue_id;
      if (urgent && clickedGeneration) {
        const inserted = await interjectQueueItem(target.sessionId, queued.queue_id, clickedGeneration);
        setError(!inserted.ok);
        setNotice(inserted.ok
          ? "插入请求已受理，等待当前 Run 安全接收 · " + receipt
          : (inserted.detail || "插入未确认，请查看目标队列状态。") + " · " + receipt);
      } else {
        setNotice("已加入目标会话队列，空闲时自动派发 · " + receipt);
      }
      // Only refresh the currently displayed target, not another session's queue.
      if (sessionStore.getState().currentSessionId === target.sessionId) void refreshQueue(target.sessionId, true);
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  return (
    <section ref={sectionRef} aria-label={"协助 " + target.label} data-testid="coordination-action"
      style={{ padding: 8, border: "1px solid rgba(128,128,128,0.35)", borderRadius: 8, margin: "4px 0" }}>
      <strong>{target.label}</strong>
      <div style={{ fontSize: 11, overflowWrap: "anywhere" }}>{target.sessionId}</div>
      <div role="status" style={{ margin: "4px 0" }}>
        {!allowed ? "此会话来源不可判定（非 Web/飞书/CLI/企业微信人类入口），仅可查看。"
          : status === null ? "运行状态未确认，可普通排队"
          : status.running ? "当前 Run 运行中" : "当前无可见 Web Run，排队后后台自动派发"}
      </div>
      <textarea aria-label="协助指令" value={message} disabled={!allowed || busy}
        onChange={(event) => setMessage(event.target.value)}
        placeholder="输入需要目标会话执行的指令"
        rows={3} style={{ width: "100%", boxSizing: "border-box", resize: "vertical", fontSize: 14 }} />
      <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
        <button type="button" className="v2-btn ghost" style={{ minHeight: 44 }}
          disabled={!allowed || busy || !message.trim()} onClick={() => void send(false)}>
          闭环协调（自动跟进）
        </button>
        <button type="button" className="v2-btn ghost" style={{ minHeight: 44 }}
          disabled={!allowed || busy || !message.trim() || !generation} onClick={() => void send(true)}>
          紧急插入（仅当前 Run）
        </button>
        <button type="button" className="v2-btn ghost" style={{ minHeight: 44 }} disabled={busy} onClick={onClose}>关闭</button>
      </div>
      {notice && <div role={error ? "alert" : "status"} style={{ overflowWrap: "anywhere" }}>{notice}</div>}
      <CoordinationCases sessionId={target.sessionId} refreshKey={caseRefresh} />
    </section>
  );
}


type CoordinationCase = {case_id:string;session_id:string;state:string;attempt:number;queue_id?:string;queue_status?:string;reason?:string;next_due_at?:number;feedback?:{user_event_seq?:number;model_request_seq?:number;model_feedback_seq?:number;model?:string;final_reply_verified?:boolean;final_reply_seq?:number;run_end_seq?:number;run_end_reason?:string};closure?:{authority:string;evidence:string}};

/** On-demand read view. The existing server tick, not the browser, owns follow-up. */
export function CoordinationCases({sessionId,refreshKey,openSession}:{sessionId?:string;refreshKey?:unknown;openSession?:(id:string)=>void}) {
  const [rows,setRows]=useState<CoordinationCase[]>([]);
  const [notice,setNotice]=useState("");
  const [refresh,setRefresh]=useState(0);
  const [evidence,setEvidence]=useState<Record<string,string>>({});
  const [busy,setBusy]=useState(false);
  const sessions=useSessions();
  useEffect(()=>{
    const controller=new AbortController();
    void fetchRead<{cases:CoordinationCase[]}>("/api/v1/task-center/coordination"+(sessionId?`?session_id=${encodeURIComponent(sessionId)}`:""),{signal:controller.signal}).then(r=>{
      if(controller.signal.aborted)return;
      if(r.status===200&&Array.isArray(r.data.cases)){setRows(r.data.cases);setNotice("");}
      else {setRows([]);setNotice("协调事项读取未确认");}
    });
    return ()=>controller.abort();
  },[sessionId,refresh,refreshKey]);
  const resolve=async(c:CoordinationCase,action:"confirm"|"resume")=>{
    if(busy)return;setBusy(true);
    try {
      const r=await api<CoordinationCase & {detail?:string}>(`/api/v1/task-center/coordination/${encodeURIComponent(c.case_id)}/resolve`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session_id:c.session_id,action,evidence:evidence[c.case_id]||""})});
      if(r.status===200){setRows(old=>old.map(x=>x.case_id===c.case_id?r.data:x));setNotice("");}
      else setNotice(r.data.detail||"操作未确认，请刷新核验");
    }finally{setBusy(false);}
  };
  const labels:Record<string,string>={open:"跟进中",awaiting_verification:"模型已回复，待核验结果",waiting_dependency:"等待依赖/审批",hold:"待处置",closed:"人工核验关闭",cancelled:"已取消"};
  return <section aria-label="协调闭环事项" style={{marginTop:8}}>
    <div style={{display:"flex",alignItems:"center",gap:6}}><strong>协调闭环</strong><button type="button" className="v2-btn ghost" onClick={()=>setRefresh(n=>n+1)}>刷新回执</button></div>
    {notice&&<p role="status">{notice}</p>}
    {rows.length===0&&!notice&&<p>暂无已登记事项</p>}
    {rows.map(c=><article key={c.case_id} style={{borderTop:"1px solid rgba(128,128,128,.3)",padding:"6px 0",overflowWrap:"anywhere"}}>
      <strong>{labels[c.state]||c.state} · 第 {c.attempt+1} 轮</strong>
      <div>{sessions.find(s=>s.session_id===c.session_id)?.title||c.session_id} {openSession&&<button type="button" className="v2-btn ghost" onClick={()=>openSession(c.session_id)}>打开会话</button>}</div>
      <small>事项 {c.case_id} · 队列 {c.queue_status||"未确认"}</small>
      <div>会话接收：{c.feedback?.user_event_seq??"未确认"} · 模型请求：{c.feedback?.model_request_seq??"未确认"}</div>
      <div>模型反馈：{c.feedback?.model_feedback_seq?`${c.feedback.model||""} / ${c.feedback.model_feedback_seq}`:"未确认"} · 最终回复：{c.feedback?.final_reply_verified?c.feedback.final_reply_seq:"未确认"}</div>
      <div>Run 终态：{c.feedback?.run_end_reason||"未确认"} {c.reason||""}</div>
      {["open","waiting_dependency"].includes(c.state)&&c.next_due_at&&<small>下次巡查：{new Date(c.next_due_at*1000).toLocaleString()}</small>}
      {c.closure&&<div>人工核验依据：{c.closure.evidence}</div>}
      {c.state!=="closed"&&c.state!=="cancelled"&&c.feedback?.final_reply_verified&&<><input aria-label="实际结果证据" placeholder="实际结果或证据引用" value={evidence[c.case_id]||""} onChange={e=>setEvidence(old=>({...old,[c.case_id]:e.target.value}))}/><button type="button" className="v2-btn ghost" disabled={busy||!evidence[c.case_id]?.trim()} onClick={()=>void resolve(c,"confirm")}>确认实际结果并关闭</button></>}
      {["waiting_dependency","awaiting_verification","hold"].includes(c.state)&&<button type="button" className="v2-btn ghost" disabled={busy} onClick={()=>void resolve(c,"resume")}>继续跟进</button>}
    </article>)}
  </section>;
}
