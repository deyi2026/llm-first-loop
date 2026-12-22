import { useEffect, useRef, useState } from "react";
import { fetchRead } from "../../core/api";
import { useGoalFocus } from "../../core/goalFocus";

interface GoalSummary {
  goal_id: string; objective: string; status: string; owner_session_id: string; aggregate_plan?: boolean;
  blocked_reason?: string; archived_at?: string; archive_reason?: string; updated_at?: string; last_checkpoint?: { what?: string; next?: string };
  continuation_notice?: string; continuation_notice_code?: string;
}
interface GoalPage { available: boolean; goals: GoalSummary[]; visible_count: number; has_more: boolean; window_truncated: boolean; degraded: string[] }
interface GoalTask { task_id: string; title: string; status: string; frontier_state: string; blocked_reason?: string; evidence_verification_status?: string; acceptance?: string[]; dependencies?: string[] }
interface PlanTask {id:string;title?:string;state:string;target_session?:string;child_goal_id?:string;depends_on?:string[];queue_status?:string;blocked_reason?:string;followup_attempt?:number|null;followup_queue_status?:string|null;followup_exhausted?:boolean;next_due?:number|null}
interface GoalDetail extends GoalSummary { dispatch_plan?:PlanTask[]; plan_completion_receipt?:boolean; followup_limit?:number; task_data_available: boolean; task_count?: number; done_count?: number; open_count?: number; ready_count?: number; tasks: GoalTask[]; tasks_truncated?: boolean; degraded: string[] }
const labels: Record<string,string> = {active:"进行中",blocked:"阻塞",complete:"已完成",archived:"已归档",ready:"可执行",pending:"待执行",in_progress:"执行中",done:"已完成",waiting_cross_goal:"等待其他目标",blocked_upstream:"上游阻塞",unreachable:"不可达",verified:"验收证据已核验",waiting_dependencies:"等待前置任务",awaiting_dispatch:"等待后台调度",goal_active:"子目标进行中（不等于 Run 已启动）",goal_blocked:"子目标阻塞",goal_complete:"子目标已关闭，验收仍待核对",scope_unavailable:"会话不在当前范围",binding_conflict:"任务绑定冲突",queued:"已排队",run_ended_unverified:"Run 已结束，验收证据待补齐",dispatch_terminal_unverified:"派工已失败或取消，待处置",dispatch_hold:"派工阻塞",followup_sent:"验收跟进已送达（等待 owner 核对证据）",followup_in_flight:"验收跟进待投递（尚未送达 owner）",followup_retry_due:"跟进失败（等待下一次有界巡查）",followup_hold:"验收跟进暂停（待核对原因）",waiting_batch:"等待本轮调度批次"};
const label = (s: string) => labels[s] ?? s;
// V12-D2-30①：重新对齐的有界参数（时间窗 + 次数上界）——不轮询、不无限滚动、不抢用户滚动焦点。
const FOCUS_REALIGN_WINDOW_MS = 4000;
const FOCUS_REALIGN_MAX = 5;
function scrollableAncestor(el: HTMLElement|null): HTMLElement|null {
  let p = el?.parentElement ?? null;
  while (p) {
    const oy = typeof getComputedStyle === "function" ? getComputedStyle(p).overflowY : "";
    if (oy === "auto" || oy === "scroll" || oy === "overlay") return p;
    p = p.parentElement;
  }
  return null;
}
export function GoalProgress({openSession, knownSessionIds, canAssist, onAssist, refreshKey}: {openSession: (id:string)=>void; knownSessionIds: ReadonlySet<string>; canAssist:(id:string)=>boolean; onAssist:(id:string,label:string)=>void; refreshKey?:object|null}) {
  const [status,setStatus] = useState("active");
  const [offset,setOffset] = useState(0);
  const [refresh,setRefresh] = useState(0);
  const [page,setPage] = useState<GoalPage|null>(null);
  const [selected,setSelected] = useState<string|null>(null);
  const [detail,setDetail] = useState<GoalDetail|null>(null);
  const [error,setError] = useState("");
  const [detailError,setDetailError] = useState("");
  // V12-D2-04（UI-01）：接续行「在任务中心打开目标详情」→ 本组件按 id 读取权威详情。
  const focusedRowRef = useRef<HTMLDivElement|null>(null);
  // V12-D2-30①：跳转聚焦后的对齐会话——首次无条件滚动；其后只在上方内容异步增长（DOM 变更）
  // 且用户尚未滚动时重新对齐，受时间窗与次数上界约束；不轮询、不无限 setTimeout、不抢用户滚动焦点。
  const focusAlign = useRef<{pending:boolean;startedAt:number;realigns:number;userScrolled:boolean;stop:(()=>void)|null}>({pending:false,startedAt:0,realigns:0,userScrolled:false,stop:null});
  useGoalFocus("goal-progress", (goalId)=>{
    setDetail(null);setSelected(goalId);
    focusAlign.current.stop?.();
    focusAlign.current={pending:true,startedAt:Date.now(),realigns:0,userScrolled:false,stop:null};
  });
  // V12-D2-27（详情定位）+ V12-D2-30①（异步增长后重新对齐）：任务中心主体是滚动容器
  // （conversation.css .v2-evo-body overflow-y:auto / .v2-lane-board-scroll overflow:auto）。
  // 手动点行不滚动（用户已在可见区）；行未渲染时等下一次渲染再试。
  useEffect(()=>{
    const st=focusAlign.current;
    if(!st.pending||st.stop)return;
    const el=focusedRowRef.current;
    if(!el||typeof el.scrollIntoView!=="function")return;
    el.scrollIntoView({block:"start",inline:"nearest"});
    const finish=()=>{st.pending=false;st.stop?.();st.stop=null;};
    const onUserScroll=()=>{st.userScrolled=true;finish();};
    const realign=()=>{
      if(!st.pending||st.userScrolled)return;
      if(Date.now()-st.startedAt>FOCUS_REALIGN_WINDOW_MS||st.realigns>=FOCUS_REALIGN_MAX){finish();return;}
      const row=focusedRowRef.current;
      if(!row||typeof row.scrollIntoView!=="function")return;
      st.realigns+=1;
      row.scrollIntoView({block:"start",inline:"nearest"});
    };
    const root=scrollableAncestor(el)??document.body;
    const observer=typeof MutationObserver==="function"?new MutationObserver(()=>realign()):null;
    observer?.observe(root,{childList:true,subtree:true,attributes:true,characterData:true});
    window.addEventListener("wheel",onUserScroll,{passive:true});
    window.addEventListener("touchmove",onUserScroll,{passive:true});
    window.addEventListener("keydown",onUserScroll,{passive:true});
    window.addEventListener("pointerdown",onUserScroll,{passive:true});
    st.stop=()=>{
      observer?.disconnect();
      window.removeEventListener("wheel",onUserScroll);
      window.removeEventListener("touchmove",onUserScroll);
      window.removeEventListener("keydown",onUserScroll);
      window.removeEventListener("pointerdown",onUserScroll);
    };
  });
  // 卸载（含 StrictMode 重挂）只拆监听/observer，保留 pending：重挂后仍能完成对齐。
  useEffect(()=>()=>{focusAlign.current.stop?.();focusAlign.current.stop=null;},[]);
  // 聚焦目标不在当前列表页时补一行：不伪造列表事实，只按 id 读详情并如实标注。
  const focusedRow: GoalSummary[] | null = selected && page && !page.goals.some((g)=>g.goal_id===selected)
    ? [{ goal_id: selected, objective: "", status: "", owner_session_id: "", blocked_reason: "不在当前列表页；按 id 经鉴权详情入口读取" }]
    : null;
  useEffect(()=>{
    const controller = new AbortController();
    setError("");
    void fetchRead<GoalPage>(`/api/v1/task-center/goals?status=${status}&offset=${offset}`,{signal:controller.signal}).then(r=>{
      if(controller.signal.aborted)return;
      if(r.status===200 && r.data.available && Array.isArray(r.data.goals))setPage(r.data);
      else setError(r.status===401?"请重新登录":"目标数据暂不可用，请重试");
    });
    return ()=>controller.abort();
  },[status,offset,refresh,refreshKey]);
  useEffect(()=>{
    setDetailError("");
    if(!selected)return;
    const controller=new AbortController();
    void fetchRead<GoalDetail>(`/api/v1/task-center/goals/${encodeURIComponent(selected)}`,{signal:controller.signal}).then(r=>{
      if(controller.signal.aborted)return;
      if(r.status===200 && r.data.goal_id===selected)setDetail(r.data);
      else setDetailError(r.status===401?"请重新登录":r.status===404?"后端未找到该目标（404 goal_not_found）":r.status===503?"目标详情暂不可用（503），请刷新核对":"目标详情不可用，请刷新核对");
    });
    return ()=>controller.abort();
  },[selected,refresh,refreshKey]);
  const pendingPlan = detail?.dispatch_plan?.filter((t)=>t.state!=="verified") || [];
  const followupExhaustedAll = pendingPlan.length>0 && pendingPlan.every((t)=>t.followup_exhausted);
  const followupLimit = detail?.followup_limit;
  const followupExhaustedText = followupLimit
    ? `已用完 ${followupLimit} 次补证询问。系统仍会检查新证据，不再自动催问。`
    : "补证询问已用尽。系统仍会检查新证据，不再自动催问。";
  return <section aria-label="目标进度" data-testid="tasks-goals" style={{padding:8}}>
    <div className="v2-task-actions">
      {[["active","进行中"],["blocked","阻塞"],["complete","已完成"],["archived","已归档"],["all","全部"]].map(([key,text])=><button key={key} type="button" className="v2-btn ghost" aria-pressed={status===key} style={{minHeight:44}} onClick={()=>{if(status===key&&offset===0){if(error)setRefresh(n=>n+1);return;}setPage(null);setStatus(key);setOffset(0);setSelected(null);}}>{text}</button>)}
      <button type="button" className="v2-btn ghost" style={{minHeight:44}} onClick={()=>setRefresh(n=>n+1)}>刷新目标</button>
    </div>
    {error?<p role="alert">{error}</p>:!page?<p role="status">读取目标中…</p>:<>
      <p>当前工作区可见 {page.visible_count} 个目标{page.window_truncated?" · 历史窗口已截断":""}</p>
      {page.goals.length===0?<p>当前快照没有匹配目标</p>:null}
      {(focusedRow?[...page.goals,...focusedRow]:page.goals).map(g=><div key={g.goal_id} ref={g.goal_id===selected?focusedRowRef:undefined} className="v2-task-row" data-testid="goal-row" style={{flexWrap:"wrap"}}>
        <div className="v2-task-main"><button type="button" className="v2-btn ghost" style={{minHeight:44,whiteSpace:"normal",textAlign:"left"}} aria-expanded={selected===g.goal_id} onClick={()=>{setDetail(null);setSelected(selected===g.goal_id?null:g.goal_id);}}>{g.objective||g.goal_id}</button><span className="v2-task-meta">{g.goal_id} · {label(g.status)}</span><span className="v2-task-meta">最后更新：{g.updated_at||"未提供"}</span>{g.blocked_reason?<span className="v2-task-blocked">{g.blocked_reason}</span>:null}{g.archive_reason?<span className="v2-task-meta">归档依据：{g.archive_reason}</span>:null}</div>
        {g.aggregate_plan?<span className="v2-task-meta">自主协作计划</span>:<button type="button" className="v2-btn ghost" style={{minHeight:44}} disabled={!knownSessionIds.has(g.owner_session_id)} onClick={()=>openSession(g.owner_session_id)}>打开会话</button>}
        {!g.aggregate_plan&&canAssist(g.owner_session_id)?<button type="button" className="v2-btn ghost" style={{minHeight:44}} onClick={()=>onAssist(g.owner_session_id,`${g.goal_id} · ${g.objective.slice(0,80)}`)}>协调目标</button>:null}
        {selected===g.goal_id?<div style={{width:"100%",overflowWrap:"anywhere"}} data-testid={focusedRow&&g.goal_id===selected?"goal-detail-by-id":"goal-detail"}>
          {detailError?<p role="alert">{detailError}</p>:(!detail||detail.goal_id!==g.goal_id)?<p role="status">读取任务详情…</p>:<>
            <p>{detail.last_checkpoint?.what||"暂无检查点"}</p>{detail.last_checkpoint?.next?<p>下一步：{detail.last_checkpoint.next}</p>:null}{detail.archive_reason?<p>归档依据：{detail.archive_reason}{detail.archived_at?`（${detail.archived_at}）`:""}</p>:null}{detail.continuation_notice?<p role="status" data-testid="continuation-notice">{detail.continuation_notice}</p>:null}
            {detail.dispatch_plan?.length?<section aria-label="计划任务进度" data-testid="dispatch-plan-progress"><p>计划验收 {detail.dispatch_plan.filter(t=>t.state==="verified").length} / {detail.dispatch_plan.length} · {detail.plan_completion_receipt?"已登记自动收口回执":"待全部确认条件满足"}</p>{followupExhaustedAll?<p role="status" data-testid="followup-exhausted">{followupExhaustedText}</p>:<p style={{opacity:0.75}}>后台巡查持续跟进：依赖满足、证据补齐或跟进送达后自动接续，无需重复派工。</p>}{detail.dispatch_plan.map(t=><div key={t.id} style={{padding:"6px 0"}}><strong>{t.id} {t.title||""}</strong> · {label(t.state)}{t.depends_on?.length?<p>依赖：{t.depends_on.join(", ")}</p>:null}{t.blocked_reason?<p>{t.blocked_reason}</p>:null}{t.state!=="verified"&&t.followup_attempt?{queued:"跟进消息待投递（尚未送达）",claimed:"跟进消息投递中",interject_pending:"跟进消息等待 Run 窗口",completed:"跟进已送达（等待 owner 核对）",failed:t.next_due?"跟进失败（退避后重新询问证据）":"跟进失败（需人工核对）",hold:"跟进暂扣（待核对准入）"}[t.followup_queue_status||""]||null:null}{t.state!=="verified"&&t.followup_exhausted?<p role="status">{followupExhaustedText}</p>:null}{t.followup_attempt&&t.next_due?<p style={{opacity:0.75}}>下一次跟进巡查：{new Date(t.next_due*1000).toLocaleString()}</p>:null}{t.child_goal_id?<p>{t.child_goal_id}</p>:null}{t.target_session&&knownSessionIds.has(t.target_session)?<button type="button" className="v2-btn ghost" style={{minHeight:44}} onClick={()=>openSession(t.target_session!)}>打开执行会话</button>:null}</div>)}</section>:null}
            {detail.aggregate_plan?null:detail.task_data_available?<><p>已完成 {detail.done_count??"未知"} / {detail.task_count??"未知"} · 可执行 {detail.ready_count??"未知"} · 未收口 {detail.open_count??"未知"}</p>{detail.tasks.map(t=><div key={t.task_id} data-testid="goal-task" style={{padding:"8px 0",borderTop:"1px solid var(--v2-border, #8884)"}}><strong>{t.title}</strong> · {label(t.frontier_state)}{t.blocked_reason?<p>{t.blocked_reason}</p>:null}{t.evidence_verification_status?<p>证据：{t.evidence_verification_status}</p>:null}{t.dependencies?.length?<p>依赖：{t.dependencies.join(", ")}</p>:null}{t.acceptance?.map((a,i)=><div key={i}>验收：{a}</div>)}</div>)}{detail.tasks_truncated?<p>任务列表已截断，不能据此判断完成。</p>:null}</>:<p role="status">任务账本不可用，不能确认任务完成。</p>}
            {detail.degraded?.length?<p role="status">部分证据待核对</p>:null}
          </>}
        </div>:null}
      </div>)}
      {offset>0?<button type="button" className="v2-btn ghost" onClick={()=>{setPage(null);setOffset(n=>Math.max(0,n-30));setSelected(null);}}>上一页</button>:null}
      {page.has_more?<button type="button" className="v2-btn ghost" onClick={()=>{setPage(null);setOffset(n=>n+30);setSelected(null);}}>下一页</button>:null}
    </>}
  </section>;
}
