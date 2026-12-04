import { useEffect, useRef, useState } from "react";
import { api, fetchRead } from "../../core/api";

type Candidate = { session_id: string; title?: string };
type PlannedTask = { id: string; title: string; instruction: string; acceptance: string[]; depends_on: string[]; target_session: string };
type Attempt = { requested_model: string; observed_model?: string; result: string; reason?: string; elapsed_ms: number };
type Preview = { state: "preview"; tasks: PlannedTask[]; attempts: Attempt[]; elapsed_ms: number; scope_token?: string };
type Confirmation = {state:"confirmed";goal_id:string;goal_status:string;dispatch?:{state:string;reason?:string;wake_requested?:boolean}};

export function GoalPlanner({candidates, openSession}: {candidates: Candidate[]; openSession: (id: string)=>void}) {
  const [available,setAvailable] = useState<boolean|null>(null);
  const [objective,setObjective] = useState("");
  const [selected,setSelected] = useState<string[]>([]);
  const [search,setSearch] = useState("");
  const [preview,setPreview] = useState<Preview|null>(null);
  const [manualScope,setManualScope] = useState("");
  const [editing,setEditing] = useState(false);
  const [operation,setOperation] = useState("");
  const [receipt,setReceipt] = useState<Confirmation|null>(null);
  const [confirmAttempted,setConfirmAttempted] = useState(false);
  const [error,setError] = useState("");
  const [failedAttempts,setFailedAttempts] = useState<Attempt[]>([]);
  const [busy,setBusy] = useState(false);
  const [refresh,setRefresh] = useState(0);
  const active = useRef<AbortController|null>(null);
  const sending = useRef(false);
  useEffect(()=>{
    const c=new AbortController();setAvailable(null);setManualScope("");setError("");
    void fetchRead<{available:boolean;manual_available?:boolean;scope_token?:string}>("/api/v1/task-center/planner/status",{signal:c.signal}).then(r=>{
      if(c.signal.aborted)return;
      setAvailable(r.status===200 && r.data.available===true);
      setManualScope(r.status===200&&r.data.manual_available&&r.data.scope_token?r.data.scope_token:"");
      if(r.status!==200)setError("短 Router 状态读取失败，请重试。");
    });
    return ()=>c.abort();
  },[refresh]);
  useEffect(()=>()=>active.current?.abort(),[]);
  const filtered=candidates.filter(c=>`${c.title||""} ${c.session_id}`.toLowerCase().includes(search.trim().toLowerCase()));
  const visible=filtered.slice(0,30);
  const validSelection=selected.length>0&&selected.every(id=>candidates.some(c=>c.session_id===id));
  const submit=async()=>{
    if(sending.current||confirmAttempted||!available||!objective.trim()||!validSelection||selected.length>8)return;
    const controller=new AbortController();active.current=controller;sending.current=true;setBusy(true);setPreview(null);setError("");setFailedAttempts([]);
    try {
      const r=await api<Preview & {detail?: string|{code?:string;attempts?:Attempt[]}}>("/api/v1/task-center/planner/preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({objective:objective.trim(),session_ids:selected}),signal:controller.signal});
      if(controller.signal.aborted)return;
      if(r.status===200&&r.data.state==="preview"&&Array.isArray(r.data.tasks)){
        setPreview(r.data);setEditing(false);setReceipt(null);setConfirmAttempted(false);
        setOperation(Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join(""));
      }
      else {
        const detail=typeof r.data.detail==="string"?r.data.detail:r.data.detail?.code;
        setFailedAttempts(typeof r.data.detail==="object"&&Array.isArray(r.data.detail?.attempts)?r.data.detail.attempts:[]);
        setError(detail==="router_busy"?"短 Router 正在处理另一项规划，请稍后重试。":`未生成计划（${detail||"网络或服务异常"}），未派工。`);
      }
    }finally{sending.current=false;if(!controller.signal.aborted)setBusy(false);}
  };
  const newOperation=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("");
  const blankTask=(i:number):PlannedTask=>({id:`T${i}`,title:i===1?objective.trim().slice(0,160):"",instruction:i===1?objective.trim().slice(0,1200):"",acceptance:[""],depends_on:[],target_session:selected[0]||""});
  const manual=()=>{
    if(!manualScope||!validSelection||!objective.trim()||busy||confirmAttempted)return;
    setPreview({state:"preview",tasks:[blankTask(1)],attempts:[],elapsed_ms:0,scope_token:manualScope});
    setEditing(true);setReceipt(null);setError("");setFailedAttempts([]);setOperation(newOperation());
  };
  const editTask=(id:string,patch:Partial<PlannedTask>)=>setPreview(p=>p?{...p,tasks:p.tasks.map(t=>t.id===id?{...t,...patch}:t)}:p);
  const validTasks=!!preview?.tasks.length&&preview.tasks.every((t,i)=>t.title.trim()&&t.instruction.trim()&&t.acceptance.length&&t.acceptance.every(a=>a.trim())&&selected.includes(t.target_session)&&candidates.some(c=>c.session_id===t.target_session)&&t.depends_on.filter(Boolean).every(d=>preview.tasks.slice(0,i).some(p=>p.id===d))&&new Set(t.depends_on.filter(Boolean)).size===t.depends_on.filter(Boolean).length);
  const confirm=async()=>{
    if(sending.current||receipt||!preview?.scope_token||!operation||!validTasks)return;
    const controller=new AbortController();active.current=controller;sending.current=true;setBusy(true);setConfirmAttempted(true);setError("");
    try{
      const r=await api<Confirmation & {detail?:string}>("/api/v1/task-center/planner/confirm",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({operation_id:operation,objective:objective.trim(),tasks:preview.tasks.map(t=>({...t,depends_on:t.depends_on.filter(Boolean)})),scope_token:preview.scope_token}),signal:controller.signal});
      if(controller.signal.aborted)return;
      if(r.status===200&&r.data.state==="confirmed"&&r.data.goal_id===`GOAL-PLAN-${operation}`)setReceipt(r.data);
      else setError(`确认未取得回执（${r.data.detail||"网络或服务异常"}）。请使用同一操作号重试或到目标进度核对，不要重新派工。`);
    }finally{sending.current=false;if(!controller.signal.aborted)setBusy(false);}
  };
  return <section data-testid="goal-planner" aria-label="智能目标规划" style={{padding:8}}>
    <p>明确任务可手动编排，无需模型；复杂目标可选短 Router。确认后后台按依赖调度，全部已确认验收条件满足时自动收口。</p>
    {available===null?<p role="status">检查 Router 配置…</p>:!available?<p role="status">短 Router 尚未配置或未启用。<button type="button" className="v2-btn ghost" onClick={()=>setRefresh(n=>n+1)}>重新检查</button></p>:null}
    <label>总体目标<textarea aria-label="总体目标" value={objective} maxLength={4000} rows={4} disabled={busy||(!available&&!manualScope)||confirmAttempted} onChange={e=>{setObjective(e.target.value);setPreview(null);}} style={{width:"100%",boxSizing:"border-box"}}/></label>
    <p>选择允许参与的会话（已选 {selected.length}；智能规划单次最多 8 个，手动编排不受此限制）</p>
    <input aria-label="搜索候选会话" value={search} onChange={e=>setSearch(e.target.value)} placeholder="按会话标题或 ID 搜索" style={{width:"100%",boxSizing:"border-box",minHeight:44}}/>
    {selected.length?<p>{selected.map(id=>candidates.find(c=>c.session_id===id)?.title||id).join(" · ")}</p>:null}
    <div style={{maxHeight:220,overflowY:"auto"}}>{visible.map(c=><label key={c.session_id} style={{display:"flex",alignItems:"center",gap:8,minHeight:44,overflowWrap:"anywhere"}}><input type="checkbox" checked={selected.includes(c.session_id)} disabled={busy||(!available&&!manualScope)||confirmAttempted} onChange={e=>{setSelected(ids=>e.target.checked?[...ids,c.session_id]:ids.filter(id=>id!==c.session_id));setPreview(null);}}/>{c.title||c.session_id}</label>)}</div>
    {filtered.length>30?<p>仅显示前 30 项，请搜索定位其他会话。</p>:null}
    <button type="button" className="v2-btn ghost" style={{minHeight:44}} disabled={!available||busy||confirmAttempted||!objective.trim()||!validSelection||selected.length>8} onClick={()=>void submit()}>{busy?"正在规划…（尚未派工）":"生成任务计划"}</button>
    <button type="button" className="v2-btn ghost" style={{minHeight:44}} disabled={!manualScope||busy||confirmAttempted||!objective.trim()||!validSelection} onClick={manual}>手动编排任务（无需模型）</button>
    {error?<p role="alert">{error}</p>:null}
    {error&&failedAttempts.length>0?<div data-testid="goal-plan-failed-attempts">{failedAttempts.map((a,i)=><p key={i}>{a.requested_model}{a.observed_model?` → ${a.observed_model}`:""} · {a.result}{a.reason?` (${a.reason})`:""} · {a.elapsed_ms}ms</p>)}</div>:null}
    {preview?<div data-testid="goal-plan-preview">
      <p>计划草案 · {preview.tasks.length} 项 · {preview.elapsed_ms}ms · {receipt?"计划已确认，查看正式 Goal 进度":confirmAttempted?"确认回执待核对":"未派工"}</p>
      {preview.attempts.map((a,i)=><p key={i}>{a.requested_model}{a.observed_model?` → ${a.observed_model}`:""} · {a.result}{a.reason?` (${a.reason})`:""} · {a.elapsed_ms}ms</p>)}
      {!confirmAttempted&&!editing?<button type="button" className="v2-btn ghost" onClick={()=>setEditing(true)}>编辑或补充验收任务</button>:null}
      {preview.tasks.map(t=><article key={t.id} data-testid="goal-plan-task" style={{padding:"8px 0",borderTop:"1px solid var(--v2-border, #8884)",overflowWrap:"anywhere"}}>
        <strong>{t.id} · {t.title}</strong>
        {editing&&!confirmAttempted?<div>
          <label>任务标题<input aria-label={`${t.id} 任务标题`} value={t.title} maxLength={160} onChange={e=>editTask(t.id,{title:e.target.value})} style={{width:"100%"}}/></label>
          <label>执行内容<textarea aria-label={`${t.id} 执行内容`} value={t.instruction} maxLength={1200} onChange={e=>editTask(t.id,{instruction:e.target.value})} style={{width:"100%"}}/></label>
          <label>验收条件（每行一项，最多四项）<textarea aria-label={`${t.id} 验收条件`} value={t.acceptance.join("\n")} onChange={e=>editTask(t.id,{acceptance:e.target.value.split("\n").slice(0,4).map(a=>a.slice(0,300))})} style={{width:"100%"}}/></label>
          <label>执行会话<select aria-label={`${t.id} 执行会话`} value={t.target_session} onChange={e=>editTask(t.id,{target_session:e.target.value})} style={{width:"100%",minHeight:44}}>{selected.map(id=><option key={id} value={id}>{candidates.find(c=>c.session_id===id)?.title||id}</option>)}</select></label>
          <label>前置任务编号（逗号分隔，仅真实依赖）<input aria-label={`${t.id} 前置任务`} value={t.depends_on.join(",")} onChange={e=>editTask(t.id,{depends_on:e.target.value.split(/[,，]/).map(d=>d.trim())})} style={{width:"100%"}} placeholder="例如 T1,T2"/></label>
        </div>:<><p>{t.instruction}</p><p>依赖：{t.depends_on.join(", ")||"无（可先执行）"}</p>{t.acceptance.map((a,i)=><div key={i}>验收：{a}</div>)}</>}
        <p>建议会话：{candidates.find(c=>c.session_id===t.target_session)?.title||t.target_session}</p>
        <button type="button" className="v2-btn ghost" style={{minHeight:44}} disabled={!candidates.some(c=>c.session_id===t.target_session)} onClick={()=>openSession(t.target_session)}>打开建议会话</button>
      </article>)}
      {editing&&!confirmAttempted?<div><button type="button" className="v2-btn ghost" onClick={()=>setPreview(p=>p?{...p,tasks:[...p.tasks,blankTask(p.tasks.length+1)]}:p)}>添加任务</button>{preview.tasks.length>1?<button type="button" className="v2-btn ghost" onClick={()=>setPreview(p=>p?{...p,tasks:p.tasks.slice(0,-1)}:p)}>删除末项</button>:null}</div>:null}
      {preview.scope_token?<div style={{padding:"8px 0"}}>
        <p>确认即认可此任务图覆盖总体目标的验收条件。需要集成测试、独审、交付或实机验收时，请作为明确任务列入；不会自动追加主统筹复验。</p>
        {confirmAttempted?<p>操作号：GOAL-PLAN-{operation}</p>:null}
        {receipt?<div role="status" data-testid="goal-plan-confirmed"><strong>正式计划已登记</strong><p>{receipt.goal_id} · {receipt.goal_status}</p><p>{receipt.dispatch?.state==="hold"?`派工等待：${receipt.dispatch.reason}`:"后台按依赖调度；登记不等于已执行。请到目标进度查看。"}</p><button type="button" className="v2-btn ghost" onClick={()=>{setPreview(null);setReceipt(null);setConfirmAttempted(false);setEditing(false);setObjective("");setOperation("");}}>新建计划</button></div>:<button type="button" className="v2-btn ghost" style={{minHeight:44}} disabled={busy||!operation||!validTasks} onClick={()=>void confirm()}>{confirmAttempted?"核对并重试同一确认":"确认计划并自动派工"}</button>}
      </div>:null}
    </div>:null}
  </section>;
}
