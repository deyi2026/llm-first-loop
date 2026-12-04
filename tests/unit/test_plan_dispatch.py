from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.core.message import ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.introspection import plan_goal_gate
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.task_evidence import TaskEvidenceVerifier
from llm_loop.introspection.task_store import TaskStore
from llm_loop.introspection.tools_goal import run_update_goal
from llm_loop.memory.evidence import (
    BlobStore,
    Coverage,
    EvidenceCapture,
    EvidenceLedgerStore,
    OwnerScope,
    Provenance,
    SourceIdentity,
    SourceKind,
    SourceVersionPolicy,
    make_capture_request,
)
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.plan_dispatch import (
    ORIGIN,
    confirm_plan,
    scope_token,
    settle_pending_plans,
    settle_plan,
)
from llm_loop.web.task_center_routes import router

OP="1"*32


def task(i,sid,deps=()):
    return {"id":f"T{i}","title":f"task {i}","instruction":f"check {i}","acceptance":[f"evidence {i}"],"depends_on":list(deps),"target_session":sid}


@pytest.fixture
def env(tmp_path):
    metas={sid:SimpleNamespace(session_id=sid,title=sid,status="active",origin_channel="web") for sid in ("owner","a","b")}
    store=SimpleNamespace(root=tmp_path/"sessions",list_sessions=lambda **kw:list(metas.values()),get_meta=metas.get,management_lease=lambda sid:nullcontext())
    engine=SimpleNamespace(session=store,workspace_root=str(tmp_path),_workspace_epoch=1,workspace_snapshot=nullcontext,
                           settings=SimpleNamespace(data_dir=str(tmp_path),coordinator_light_role="orchestrator",coordinator_light_token="configured"))
    queue=HumanTurnQueue(tmp_path,workspace_scope=str(tmp_path))
    return engine,queue,GoalStore(tmp_path/"audit"),metas


def confirm(engine,tasks=None,op=OP):
    return confirm_plan(engine,op,"overall",tasks or [task(1,"a"),task(2,"b"),task(3,"a",["T1","T2"])],scope_token(engine))


def finish(engine,goal,planned,*,wrong_acceptance=False,evidence_required=True):
    audit=engine.settings.data_dir+"/audit"
    root=engine.settings.data_dir+"/evidence"
    blobs=BlobStore(root+"/blobs")
    ledger=EvidenceLedgerStore(root+"/ledger")
    owner=OwnerScope(workspace_id=engine.workspace_root,session_id=goal["session_id"])
    req=make_capture_request(owner=owner,stable_capture_id=goal["id"],raw_observation="observed sample",acquired_at=datetime.now(UTC),tool_name="read_file",tool_call_id="call-test",source=SourceIdentity(kind=SourceKind.FILE,locator="sample.txt",version_policy=SourceVersionPolicy.SNAPSHOT_ONLY),coverage=Coverage(unit="line",start=0,end_exclusive=1,source_complete=True),provenance=Provenance(producer="test"))
    ref=EvidenceCapture(blobs,ledger).capture(req).evidence_ref.ref
    verifier=TaskEvidenceVerifier(blobs,ledger,owner_resolver=lambda:owner)
    store=TaskStore(audit,evidence_verifier=verifier)
    t=store.create(goal["id"],planned["title"],acceptance=["wrong"] if wrong_acceptance else planned["acceptance"],evidence_required=evidence_required)
    store.update(goal["id"],t.task_id,status="in_progress")
    store.update(goal["id"],t.task_id,status="done",evidence_refs=[ref])
    token=current_session_id.set(goal["session_id"])
    try:
        result=run_update_goal(None,SimpleNamespace(audit_dir=audit,ctx=SimpleNamespace(task_evidence_verifier=verifier)),{"goal_id":goal["id"],"status":"complete"})
    finally:
        current_session_id.reset(token)
    return result


def test_parallel_dag_recovery_real_queue_and_evidence(env):
    engine,queue,goals,_=env
    parent=confirm(engine)
    gid=parent["id"]
    pokes=[]
    assert confirm(engine)["id"]==gid
    result=settle_plan(engine,queue,parent,pokes.append)
    assert [r["state"] for r in result["tasks"]]==["queued","queued","waiting_dependencies"]
    assert set(pokes)=={"a","b"} and len(queue.snapshot_items())==2
    assert goals.get(gid+"-T3") is None
    # Restart/duplicate confirmation must not duplicate queue entries.
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    settle_pending_plans(engine,queue,pokes.append)
    assert len(queue.snapshot_items())==2 and len(pokes)==2
    # Premature parent completion must fail even with no open parent tasks.
    tok=current_session_id.set("owner")
    try:
        r=run_update_goal(None,SimpleNamespace(audit_dir=engine.settings.data_dir+"/audit",ctx=SimpleNamespace()),{"goal_id":gid,"status":"complete"})
        assert r.status==ToolResultStatus.FAILURE and "不是会话 Goal" in r.content
    finally:
        current_session_id.reset(tok)
    claim_a=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    claim_b=queue.dispatch_claim("b",expected_workspace_scope=engine.workspace_root)
    assert finish(engine,goals.get(gid+"-T1"),task(1,"a")).status==ToolResultStatus.SUCCESS
    settle_pending_plans(engine,queue,pokes.append)
    assert goals.get(gid+"-T3") is None
    assert finish(engine,goals.get(gid+"-T2"),task(2,"b")).status==ToolResultStatus.SUCCESS
    assert queue.mark_terminal("b",claim_b["queue_id"],"completed")
    settle_pending_plans(engine,queue,pokes.append)
    assert goals.get(gid+"-T3") is None  # previous Run/queue still owns A
    assert queue.mark_terminal("a",claim_a["queue_id"],"completed")
    settle_pending_plans(engine,queue,pokes.append)
    assert goals.get(gid+"-T3")["session_id"]=="a"
    assert len(queue.snapshot_items())==3
    assert finish(engine,goals.get(gid+"-T3"),task(3,"a",["T1","T2"])).status==ToolResultStatus.SUCCESS
    settle_pending_plans(engine,queue,pokes.append)
    assert len(queue.snapshot_items())==3 and pokes[-1]=="a"
    assert goals.get(gid)["status"]=="complete"
    assert len(goals.get(gid)["plan_completion_receipt"]["children"])==3
    settle_pending_plans(engine,queue,pokes.append)
    assert len(queue.snapshot_items())==3 and len(pokes)==3


def test_conflict_scope_and_busy_worker(env):
    engine,queue,goals,metas=env
    token=scope_token(engine)
    engine._workspace_epoch+=2
    with pytest.raises(ValueError,match="workspace_changed_retry"):
        confirm_plan(engine,OP,"overall",[task(1,"a")],token)
    with pytest.raises(ValueError,match="invalid_worker_scope"):
        confirm(engine,[task(1,"foreign")])
    goals.create("unrelated",session_id="a")
    parent=confirm(engine)
    with pytest.raises(ValueError,match="dispatch_operation_conflict"):
        confirm(engine,[task(1,"b")])
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["reason"]=="session_has_active_goal"
    assert result["tasks"][1]["state"]=="queued"
    assert len(queue.snapshot_items())==1
    metas["b"].status="archived"
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][1]["reason"]=="worker_scope_unavailable"
    engine.settings.coordinator_light_token=""
    engine.settings.coordinator_light_role=""
    assert settle_plan(engine,queue,parent,lambda sid:None)["state"]=="active"


def test_wrong_acceptance_and_cancelled_receipt_do_not_advance(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a"),task(2,"b",["T1"])])
    first=settle_plan(engine,queue,parent,lambda sid:None)["tasks"][0]
    assert queue.cancel("a",first["queue_id"])
    queue.compact(keep_n=0)
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["state"]=="hold" and result["tasks"][1]["state"]=="waiting_dependencies"
    assert queue.snapshot_items()==[]
    r=finish(engine,goals.get(parent["id"]+"-T1"),task(1,"a"),wrong_acceptance=True)
    assert r.status==ToolResultStatus.BLOCKED and "plan_task_evidence_missing" in r.content
    assert goals.get(parent["id"]+"-T2") is None


def test_concurrent_confirmation_single_goal(env):
    engine,_,goals,_=env
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids=list(pool.map(lambda _:confirm(engine)["id"],range(8)))
    assert len(set(ids))==1 and len(goals.active_dispatch_plans())==1


def test_confirm_endpoint_durable_receipt_and_wake(env):
    engine,queue,goals,_=env
    app=FastAPI()
    app.state.engine=engine
    app.include_router(router)
    wakes=[]
    app.state.queue_server_fallback=SimpleNamespace(poke_plan=lambda:wakes.append(True) or True)
    client=TestClient(app)
    url="/api/v1/task-center/planner/confirm"
    body={"operation_id":OP,"objective":"overall","tasks":[task(1,"a")],"scope_token":scope_token(engine)}
    response=client.post(url,json=body)
    assert response.status_code==200,response.text
    assert response.json()["dispatch"]=={"state":"pending","wake_requested":True}
    assert queue.snapshot_items()==[] and len(wakes)==1
    assert client.post(url,json=body).json()["goal_id"]==response.json()["goal_id"]
    assert client.post(url,json={**body,"scope_token":"0"*64}).status_code==409
    assert client.post(url,json={**body,"tasks":[{**task(1,"a"),"approved":True}]}).status_code==422


def test_shared_queue_claim_gate_and_parent_block(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a"),task(2,"b")])
    settle_plan(engine,queue,parent,lambda sid:None)
    first=queue.list_active("a")[0]
    assert queue.claim_interject("a",first["queue_id"],run_generation="unrelated") is None
    assert queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)["origin"]==ORIGIN
    goals.update(parent["id"],"blocked",reason="human hold")
    assert queue.dispatch_claim("b",expected_workspace_scope=engine.workspace_root) is None
    assert queue.list_active("b")[0]["hold_reason"]=="plan_parent_inactive"
    assert len(queue.snapshot_items())==2


def test_plan_creation_fails_closed_on_lock_error(env,monkeypatch):
    import fcntl
    engine,_,goals,_=env
    def fail(*args):raise OSError("lock unavailable")
    monkeypatch.setattr(fcntl,"flock",fail)
    with pytest.raises(OSError,match="lock unavailable"):
        confirm(engine)
    assert goals.get("GOAL-PLAN-"+OP) is None


def test_corrupt_task_ledger_does_not_release_dependency(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a"),task(2,"b",["T1"])])
    settle_plan(engine,queue,parent,lambda sid:None)
    child=goals.get(parent["id"]+"-T1")
    # 模拟 owner Run 的生命周期收尾：领取派工条目并置 completed（生产中由
    # Run 结束时的 queue 管理完成；测试里显式补齐，否则 followup 会冲突）。
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    assert queue.mark_terminal("a",claim["queue_id"],"completed")
    assert finish(engine,child,task(1,"a")).status==ToolResultStatus.SUCCESS
    path=TaskStore(engine.settings.data_dir+"/audit")._path(child["id"])
    with path.open("a") as f:
        f.write("{broken\n")
    result=settle_plan(engine,queue,parent,lambda sid:None)
    # T1 已结束但证据损坏（未验收）→ 有界幂等验收跟进（P0-C）；不释放依赖。
    assert result["tasks"][0]["state"]=="followup_sent"
    assert result["tasks"][1]["state"]=="waiting_dependencies"


@pytest.mark.parametrize("count",[1,4,8])
def test_bounded_parallel_queue_dispatch(env,count):
    engine,queue,goals,metas=env
    for i in range(count):
        sid=f"worker-{i}"
        metas[sid]=SimpleNamespace(session_id=sid,title=sid,status="active",origin_channel="web")
    parent=confirm(engine,[task(i+1,f"worker-{i}") for i in range(count)])
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert len(result["tasks"])==count and all(r["state"]=="queued" for r in result["tasks"])
    for i in range(count):
        assert queue.dispatch_claim(f"worker-{i}",expected_workspace_scope=engine.workspace_root)
    settle_pending_plans(engine,queue,lambda sid:None)
    assert len(queue.snapshot_items())==count
    assert goals.get(parent["id"])["status"]=="active"


def test_existing_recovery_tick_dispatches_confirmed_plan(env):
    from llm_loop.web.queue_recovery import QueueServerFallback
    engine,queue,goals,_=env
    engine.runner=SimpleNamespace(enabled=True)
    parent=confirm(engine,[task(1,"a")])
    fallback=QueueServerFallback(engine,queue,min_age_s=60)
    assert fallback.poke_plan()
    assert fallback.tick_once()==0  # real queue intent, no fake Run
    assert len(queue.snapshot_items())==1 and goals.get(parent["id"]+"-T1")


def test_goal_projection_and_automatic_closure(env):
    from llm_loop.introspection.task_center_projection import task_center_goal_detail
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a"),task(2,"b",["T1"])])
    gid=parent["id"]
    audit=engine.settings.data_dir+"/audit"
    settle_plan(engine,queue,parent,lambda sid:None)
    detail=task_center_goal_detail(audit,gid,allowed_session_ids={"owner","a","b"},plan_scope=parent["dispatch_binding"]["scope"])
    assert [t["state"] for t in detail["dispatch_plan"]]==["goal_active","waiting_dependencies"]
    restricted=task_center_goal_detail(audit,gid,allowed_session_ids={"owner","a"},plan_scope=parent["dispatch_binding"]["scope"])
    assert restricted["dispatch_plan"][1]=={"id":"T2","state":"scope_unavailable"}
    assert finish(engine,goals.get(gid+"-T1"),task(1,"a")).status==ToolResultStatus.SUCCESS
    settle_plan(engine,queue,parent,lambda sid:None)
    assert finish(engine,goals.get(gid+"-T2"),task(2,"b",["T1"])).status==ToolResultStatus.SUCCESS
    settle_plan(engine,queue,parent,lambda sid:None)
    assert queue.dispatch_claim("owner",expected_workspace_scope=engine.workspace_root) is None
    assert goals.get(gid)["status"]=="complete" and goals.active_dispatch_plans()==[]
    assert goals.get(gid)["plan_completion_receipt"]["authority"]=="confirmed_graph_verified_children"


def test_busy_worker_and_unrelated_queue_are_isolated(env):
    from contextlib import contextmanager

    from llm_loop.core.session import SessionMutationBusyError
    engine,queue,goals,_=env
    @contextmanager
    def lease(sid):
        if sid=="a":
            raise SessionMutationBusyError("active run")
        yield
    engine.session.management_lease=lease
    parent=confirm(engine,[task(1,"a"),task(2,"b")])
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["reason"]=="session_has_active_run" and result["tasks"][1]["state"]=="queued"
    assert goals.get(parent["id"]+"-T1") is None
    engine.session.management_lease=lambda sid:nullcontext()
    old=queue.enqueue("a","unrelated user turn")
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["reason"]=="session_has_pending_queue"
    queue.cancel("a",old["queue_id"])
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][0]["state"]=="queued"


def test_no_coordinator_no_router_no_implicit_goal(env):
    engine,queue,goals,metas=env
    engine.settings.coordinator_light_role=""
    engine.settings.coordinator_light_token=""
    metas.pop("owner")
    goals.create("existing worker goal",session_id="a")
    parent=confirm(engine,[task(1,"a"),task(2,"b")])
    assert parent["session_id"]=="" and goals.get()["objective"]=="existing worker goal"
    assert all(g["id"]!=parent["id"] for g in goals.list())
    assert goals.count()==1
    # Caller-side aggregation: without full child receipts aggregate_receipt
    # returns None, so the caller never reaches finalize (close-nothing contract).
    assert plan_goal_gate.aggregate_receipt(TaskStore(engine.settings.data_dir+"/audit"),parent,goals.dispatch_snapshot()) is None
    assert goals.get(parent["id"])["status"] == "active"
    with pytest.raises(ValueError,match="aggregate_plan_requires_verified_graph"):
        goals.update(parent["id"],"complete")
    with pytest.raises(ValueError,match="aggregate_plan_not_session_goal"):
        goals.checkpoint(parent["id"],what="fabricated")
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["reason"]=="session_has_active_goal"
    assert result["tasks"][1]["state"]=="queued"
    assert len(queue.snapshot_items())==1


def test_many_plans_and_large_graph_fair_batches(env):
    engine,queue,goals,metas=env
    engine.settings.coordinator_light_role=""
    engine.settings.coordinator_light_token=""
    for i in range(18):
        sid=f"worker-{i}"
        metas[sid]=SimpleNamespace(session_id=sid,title=sid,status="active",origin_channel="web")
    large=confirm(engine,[task(i+1,f"worker-{i}") for i in range(12)],op="0"*32)
    for i in range(6):
        confirm(engine,[task(1,f"worker-{12+i}")],op=f"{i+1:032x}")
    assert len(goals.active_dispatch_plans())==7
    cursor=settle_pending_plans(engine,queue,lambda sid:None)
    assert len(queue.snapshot_items())==8 and cursor==large["id"]
    cursor=settle_pending_plans(engine,queue,lambda sid:None,cursor=cursor)
    assert len(queue.snapshot_items())==16
    assert all(goals.get(f"GOAL-PLAN-{i+1:032x}-T1") for i in range(6))
    settle_pending_plans(engine,queue,lambda sid:None,cursor=cursor)
    assert len(queue.snapshot_items())==18
    assert goals.get(large["id"]+"-T12")


def test_archived_completed_worker_not_bottleneck(env):
    engine,queue,goals,metas=env
    parent=confirm(engine,[task(1,"a"),task(2,"b",["T1"])])
    settle_plan(engine,queue,parent,lambda sid:None)
    assert finish(engine,goals.get(parent["id"]+"-T1"),task(1,"a")).status==ToolResultStatus.SUCCESS
    metas["a"].status="archived"
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][1]["state"]=="queued"
    assert finish(engine,goals.get(parent["id"]+"-T2"),task(2,"b",["T1"])).status==ToolResultStatus.SUCCESS
    assert settle_plan(engine,queue,parent,lambda sid:None)["state"]=="complete"
    assert len(queue.snapshot_items())==2
    assert confirm(engine,[task(1,"a"),task(2,"b",["T1"])])["status"]=="complete"


def test_aggregate_visibility_workspace_not_owner(env):
    from llm_loop.introspection.task_center_projection import (
        list_task_center_goals,
        task_center_goal_detail,
    )
    engine,queue,goals,metas=env
    parent=confirm(engine,[task(1,"a")])
    scope=parent["dispatch_binding"]["scope"]
    audit=engine.settings.data_dir+"/audit"
    assert list_task_center_goals(audit,allowed_session_ids=set(),plan_scope=scope)["goals"][0]["aggregate_plan"]
    assert task_center_goal_detail(audit,parent["id"],allowed_session_ids=set(),plan_scope={**scope,"workspace":"foreign"}) is None
    assert task_center_goal_detail(audit,parent["id"],allowed_session_ids={"a"}) is None
    assert task_center_goal_detail(audit,parent["id"],allowed_session_ids={"a"},plan_scope=scope)["dispatch_plan"][0]["state"]=="awaiting_dispatch"


def test_no_finalization_if_child_evidence_corrupt(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    gid=parent["id"]
    settle_plan(engine,queue,parent,lambda sid:None)
    assert finish(engine,goals.get(gid+"-T1"),task(1,"a")).status==ToolResultStatus.SUCCESS
    with TaskStore(engine.settings.data_dir+"/audit")._path(gid+"-T1").open("a") as f:
        f.write("{broken\n")
    # Caller-side aggregation: corrupted evidence makes aggregate_receipt return None,
    # so the caller never reaches finalize (same close-nothing contract as before).
    from llm_loop.introspection.plan_goal_gate import aggregate_receipt as _agg
    assert _agg(TaskStore(engine.settings.data_dir+"/audit"),parent,goals.dispatch_snapshot()) is None
    assert goals.get(gid)["status"]=="active"


def test_finalizer_rechecks_changed_evidence_before_commit(env,monkeypatch):
    from llm_loop.introspection import plan_goal_gate
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    gid=parent["id"]
    settle_plan(engine,queue,parent,lambda sid:None)
    assert finish(engine,goals.get(gid+"-T1"),task(1,"a")).status==ToolResultStatus.SUCCESS
    original=plan_goal_gate.aggregate_receipt
    def change_after_verification(store,p,snapshot):
        receipt=original(store,p,snapshot)
        assert receipt is not None
        with store._path(gid+"-T1").open("a") as f:
            f.write("{changed\n")
        return receipt
    monkeypatch.setattr(plan_goal_gate,"aggregate_receipt",change_after_verification)
    # Caller-side aggregation (module-attribute access so the monkeypatch above
    # is observed), then finalize re-checks changed stamps and refuses to commit.
    audit_dir=engine.settings.data_dir+"/audit"
    task_store=TaskStore(audit_dir)
    verified=plan_goal_gate.aggregate_receipt(task_store,parent,goals.dispatch_snapshot())
    assert verified is not None
    assert goals.finalize_dispatch_plan(gid,scope=parent["dispatch_binding"]["scope"],generation=GoalStore.generation_of(parent),verified=verified,task_store=task_store) is None
    assert goals.get(gid)["status"]=="active"


def test_manual_http_large_plan_without_router_or_coordinator(env):
    engine,queue,goals,_=env
    engine.settings.coordinator_light_role=""
    engine.settings.coordinator_light_token=""
    app=FastAPI()
    app.state.engine=engine
    app.include_router(router)
    client=TestClient(app)
    status=client.get("/api/v1/task-center/planner/status").json()
    assert status["available"] is False and status["manual_available"] is True
    body={"operation_id":OP,"objective":"overall","tasks":[task(i+1,"a",[f"T{i}"] if i else []) for i in range(12)],"scope_token":status["scope_token"]}
    r=client.post("/api/v1/task-center/planner/confirm",json=body)
    assert r.status_code==200,r.text
    assert len(goals.get(r.json()["goal_id"])["dispatch_binding"]["tasks"])==12
    assert queue.snapshot_items()==[]
    assert client.get("/api/v1/task-center/goals").json()["goals"][0]["aggregate_plan"]
    assert client.get("/api/v1/task-center/goals/"+r.json()["goal_id"]).status_code==200
    assert client.post("/api/v1/task-center/planner/confirm",json={**body,"owner_session":"owner"}).status_code==422


def test_optional_cancelled_task_does_not_add_completion_bottleneck(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    gid=parent["id"]+"-T1"
    settle_plan(engine,queue,parent,lambda sid:None)
    store=TaskStore(engine.settings.data_dir+"/audit")
    optional=store.create(gid,"optional investigation",acceptance=["optional"],evidence_required=True)
    store.update(gid,optional.task_id,status="cancelled")
    assert finish(engine,goals.get(gid),task(1,"a")).status==ToolResultStatus.SUCCESS
    assert settle_plan(engine,queue,parent,lambda sid:None)["state"]=="complete"


def test_progress_reports_completed_run_without_evidence_even_after_compaction(env):
    from llm_loop.introspection.task_center_projection import task_center_goal_detail
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    gid=parent["id"]
    settle_plan(engine,queue,parent,lambda sid:None)
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    assert queue.mark_terminal("a",claim["queue_id"],"completed")
    queue.compact(keep_n=0)
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    detail=task_center_goal_detail(engine.settings.data_dir+"/audit",gid,allowed_session_ids={"a"},plan_scope=parent["dispatch_binding"]["scope"],queue=queue)
    assert detail["dispatch_plan"][0]["state"]=="run_ended_unverified"
    assert detail["status"]=="active" and not detail["plan_completion_receipt"]


def test_failed_run_reason_survives_compaction_without_replay(env):
    from llm_loop.introspection.task_center_projection import task_center_goal_detail
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    gid=parent["id"]
    settle_plan(engine,queue,parent,lambda sid:None)
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    assert queue.mark_terminal("a",claim["queue_id"],"failed","run_incomplete:llm_error")
    queue.compact(keep_n=0)
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    detail=task_center_goal_detail(engine.settings.data_dir+"/audit",gid,allowed_session_ids={"a"},plan_scope=parent["dispatch_binding"]["scope"],queue=queue)
    assert detail["dispatch_plan"][0]["state"]=="dispatch_terminal_unverified"
    assert detail["dispatch_plan"][0]["blocked_reason"]=="llm_error"
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][0]["state"]=="hold"
    assert queue.snapshot_items()==[] and goals.get(gid)["status"]=="active"


def test_coordination_case_followup_restart_and_exact_feedback(env, monkeypatch):
    from llm_loop.event_log.store import EventStore
    from llm_loop.web import human_turn_queue as hq
    from llm_loop.web.plan_dispatch import coordination_feedback, settle_coordination_cases
    engine,queue,_,_=env
    clock=[1000.0]
    monkeypatch.setattr(hq,"_now",lambda:clock[0])
    engine.runner=SimpleNamespace(is_running=lambda sid:False,is_sync_active=lambda sid:False)
    engine._event_store=EventStore(Path(engine.settings.data_dir)/"event_logs")
    case=queue.start_coordination("c"*32,"a","coordinate actual evidence")
    assert queue.start_coordination("c"*32,"a","coordinate actual evidence")["queue_id"]==case["queue_id"]
    with pytest.raises(ValueError,match="operation_conflict"):
        queue.start_coordination("c"*32,"b","coordinate actual evidence")
    assert queue.dispatch_claim("a",claimed_by="web",expected_workspace_scope=engine.workspace_root) is None
    assert queue.claim_interject("a",case["queue_id"]) is None
    claim=queue.dispatch_claim("a",claimed_by="server-fallback",expected_workspace_scope=engine.workspace_root)
    store=engine._event_store
    store.append("a","message.appended",{"role":"user","content":"request","metadata":{"human_turn_queue_id":claim["queue_id"]}})
    store.append("a","provider.transport.opened",{"model_id":"actual-model"})
    store.append("a","provider.transport.settled",{"model_id":"actual-model","outcome":"success","status_code":200})
    settle_coordination_cases(engine,queue,lambda sid:None)
    observed=queue.coordination_cases(engine.workspace_root)[0]
    assert observed["feedback"]["model_feedback_seq"] and not observed["feedback"].get("final_reply_verified")
    assert len(queue.snapshot_items())==1
    store.append("a","run.end",{"reason":"llm_error"})
    assert queue.mark_terminal("a",claim["queue_id"],"failed","run_incomplete:llm_error")
    queue.compact(keep_n=0)
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    clock[0]+=180
    pokes=[]
    settle_coordination_cases(engine,queue,pokes.append)
    settle_coordination_cases(engine,queue,pokes.append)
    assert pokes==["a"] and len(queue.snapshot_items())==1
    follow=queue.snapshot_items()[0]
    assert follow["origin_operation_id"]=="c"*32+"-1" and "仅供对账，不是重新授权或重发" in follow["message"]
    claim=queue.dispatch_claim("a",claimed_by="server-fallback",expected_workspace_scope=engine.workspace_root)
    store.append("a","message.appended",{"role":"user","content":"followup","metadata":{"human_turn_queue_id":claim["queue_id"]}})
    store.append("a","provider.transport.opened",{"model_id":"actual-model"})
    store.append("a","provider.transport.settled",{"model_id":"actual-model","outcome":"success","status_code":200})
    store.append("a","message.appended",{"role":"assistant","content":"evidence ready\nCOORDINATION_STATUS=DONE"})
    store.append("a","run.end",{"reason":"completed"})
    assert queue.mark_terminal("a",claim["queue_id"],"completed")
    clock[0]+=61
    settle_coordination_cases(engine,queue,pokes.append)
    row=queue.coordination_cases(engine.workspace_root)[0]
    assert row["state"]=="awaiting_verification" and row["feedback"]["final_reply_verified"]
    assert not coordination_feedback(store,"b",claim["queue_id"])
    with pytest.raises(ValueError):
        queue.resolve_coordination(row["case_id"],"a",action="confirm")
    closed=queue.resolve_coordination(row["case_id"],"a",action="confirm",evidence="actual artifact checked")
    assert closed["state"]=="closed" and closed["closure"]["authority"]=="human_confirmation"
    clock[0]+=10000
    settle_coordination_cases(engine,queue,pokes.append)
    assert pokes==["a"]


def test_coordination_wrong_reply_cancel_and_scope(env, monkeypatch):
    from llm_loop.event_log.store import EventStore
    from llm_loop.web import human_turn_queue as hq
    from llm_loop.web.plan_dispatch import coordination_feedback, settle_coordination_cases
    engine,queue,_,_=env
    clock=[1000.0]
    monkeypatch.setattr(hq,"_now",lambda:clock[0])
    engine.runner=SimpleNamespace(is_running=lambda sid:False,is_sync_active=lambda sid:False)
    engine._event_store=EventStore(Path(engine.settings.data_dir)/"event_logs")
    case=queue.start_coordination("d"*32,"a","coordination")
    assert queue.coordination_cases("foreign")==[]
    store=engine._event_store
    store.append("a","message.appended",{"role":"user","content":"other","metadata":{"human_turn_queue_id":"q_other"}})
    store.append("a","provider.transport.settled",{"model_id":"model","outcome":"success","status_code":200})
    store.append("a","message.appended",{"role":"assistant","content":"COORDINATION_STATUS=DONE"})
    store.append("a","run.end",{"reason":"completed"})
    assert not coordination_feedback(store,"a",case["queue_id"])
    assert queue.cancel("a",case["queue_id"])
    clock[0]+=10000
    settle_coordination_cases(engine,queue,lambda sid:pytest.fail("cancelled case requeued"))
    assert queue.coordination_cases(engine.workspace_root)[0]["state"]=="cancelled"


def test_coordination_api_exact_scope_idempotency_and_no_premature_close(env):
    engine,queue,_,_=env
    app=FastAPI()
    app.state.engine=engine
    app.include_router(router)
    app.state.human_turn_queues={str(Path(engine.settings.data_dir).resolve()):queue}
    wakes=[]
    app.state.queue_server_fallback=SimpleNamespace(poke_session=wakes.append)
    client=TestClient(app)
    url="/api/v1/task-center/coordination"
    body={"case_id":"e"*32,"session_id":"a","message":"verify outcome"}
    r=client.post(url,json=body)
    assert r.status_code==200
    assert client.post(url,json=body).json()["queue_id"]==r.json()["queue_id"]
    assert len(queue.snapshot_items())==1
    assert client.post(url,json={**body,"session_id":"b"}).status_code==409
    assert client.post(url,json={**body,"session_id":"foreign"}).status_code==409
    assert client.get(url+"?session_id=b").json()=={"cases":[]}
    assert client.get(url+"?session_id=a").json()["cases"][0]["case_id"]==body["case_id"]
    assert client.post(url+"/"+body["case_id"]+"/resolve",json={"session_id":"a","action":"confirm","evidence":"unverified"}).status_code==409


def test_coordination_waiting_is_periodically_inspected_without_replaying_action(env, monkeypatch):
    from llm_loop.web import human_turn_queue as hq
    engine,queue,_,_=env
    clock=[1000.0]
    monkeypatch.setattr(hq,"_now",lambda:clock[0])
    queue.start_coordination("f"*32,"a","original task")
    claim=queue.dispatch_claim("a",claimed_by="server-fallback",expected_workspace_scope=engine.workspace_root)
    assert queue.mark_terminal("a",claim["queue_id"],"completed")
    proof={"final_reply_verified":True,"status_hint":"WAITING"}
    row=queue.coordination_cases(engine.workspace_root)[0]
    assert queue.reconcile_coordination(row,proof,may_follow=True)=="waiting_dependency"
    clock[0]+=599
    assert not queue.coordination_cases(engine.workspace_root,due_only=True)
    clock[0]+=1
    row=queue.coordination_cases(engine.workspace_root,due_only=True)[0]
    assert queue.reconcile_coordination(row,proof,may_follow=True)=="followup_queued"
    assert queue.reconcile_coordination(row,proof,may_follow=True)=="unchanged"
    follow=queue.snapshot_items()[-1]
    assert "本轮仅巡查等待条件" in follow["message"] and "不替代审批" in follow["message"]
    assert "确定尚未执行的范围接续" not in follow["message"]
    assert "instruction_context" not in queue.coordination_cases(engine.workspace_root)[0]


def test_verified_child_with_completed_receipt_gets_no_followup(env):
    """P1-1 顺序证明：verified 短路在 followup 分支之前——验收达标即不发跟进。"""
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    settle_plan(engine,queue,parent,lambda sid:None)
    child=goals.get(parent["id"]+"-T1")
    # 正常成功 Run 的生产状态：原派工条目 completed + owner 真实验收达标。
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    assert queue.mark_terminal("a",claim["queue_id"],"completed")
    assert finish(engine,child,task(1,"a")).status==ToolResultStatus.SUCCESS
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["state"]=="verified"
    followups=[it for it in queue.snapshot_items() if it.get("origin")=="task_center_plan_followup"]
    assert followups==[]


def test_followup_delivered_then_owner_verifies_no_further_attempt(env):
    """P1-1 闭环：跟进送达后 owner 补齐真实证据 → verified 短路接管，无新 attempt。"""
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    settle_plan(engine,queue,parent,lambda sid:None)
    child=goals.get(parent["id"]+"-T1")
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    queue.mark_terminal("a",claim["queue_id"],"completed")
    r1=settle_plan(engine,queue,parent,lambda sid:None)
    assert r1["tasks"][0]["state"]=="followup_sent"
    assert finish(engine,child,task(1,"a")).status==ToolResultStatus.SUCCESS
    r2=settle_plan(engine,queue,parent,lambda sid:None)
    assert r2["tasks"][0]["state"]=="verified"
    followups=[it for it in queue.snapshot_items() if it.get("origin")=="task_center_plan_followup"]
    assert len(followups)==1  # 只有 attempt1，无新增


def test_failed_followup_receipt_uses_new_bounded_attempt_after_backoff(env, monkeypatch):
    from llm_loop.introspection.task_center_projection import task_center_goal_detail
    from llm_loop.web import plan_dispatch as pd
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    settle_plan(engine,queue,parent,lambda sid:None)
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    queue.mark_terminal("a",claim["queue_id"],"completed")
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][0]["state"]=="followup_sent"
    claim=queue.dispatch_claim("a",expected_workspace_scope=engine.workspace_root)
    assert claim["origin"]==pd.FOLLOWUP_ORIGIN
    assert queue.mark_terminal("a",claim["queue_id"],"failed","run_incomplete:transport")
    queue.compact(keep_n=0)
    queue=HumanTurnQueue(engine.settings.data_dir,workspace_scope=engine.workspace_root)
    parent=goals.get(parent["id"])
    detail=task_center_goal_detail(engine.settings.data_dir+"/audit",parent["id"],allowed_session_ids={"a"},plan_scope=parent["dispatch_binding"]["scope"],queue=queue)
    row=detail["dispatch_plan"][0]
    assert row["state"]=="followup_retry_due" and row["followup_attempt"]==1 and row["next_due"]
    assert row["blocked_reason"]=="transport"
    monkeypatch.setattr(pd.time,"time",lambda:row["next_due"]-1)
    settle_plan(engine,queue,parent,lambda sid:None)
    assert queue.snapshot_items()==[]
    monkeypatch.setattr(pd.time,"time",lambda:row["next_due"]+1)
    assert settle_plan(engine,queue,parent,lambda sid:None)["tasks"][0]["state"]=="followup_sent"
    settle_plan(engine,queue,parent,lambda sid:None)
    items=queue.snapshot_items()
    assert len(items)==1 and items[0]["origin_operation_id"].endswith(":followup:2")
    assert items[0]["queue_id"]!=claim["queue_id"]


@pytest.mark.parametrize("receipt,attempt", [({"status":"failed","run_reason":"revoked","terminal_at":1},1),
    ({"status":"cancelled","terminal_at":1},1), ({"status":"failed","run_reason":"transport"},1),
    ({"status":"failed","run_reason":"transport","terminal_at":1},3),
    ({"status":"completed","terminal_at":"nan"},1)])
def test_followup_does_not_retry_unknown_cancelled_or_exhausted(receipt, attempt):
    assert plan_goal_gate.followup_next_due(receipt,attempt,60) is None


def test_confirmed_acceptance_verified_even_if_model_omits_optional_hint(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a"),task(2,"b",["T1"])])
    settle_plan(engine,queue,parent,lambda sid:None)
    child=goals.get(parent["id"]+"-T1")
    assert finish(engine,child,task(1,"a"),evidence_required=False).status==ToolResultStatus.SUCCESS
    result=settle_plan(engine,queue,parent,lambda sid:None)
    assert result["tasks"][0]["state"]=="verified"
    assert goals.get(parent["id"]+"-T2") is not None


def test_confirmed_acceptance_without_hint_still_requires_verified_evidence(env):
    engine,queue,goals,_=env
    parent=confirm(engine,[task(1,"a")])
    settle_plan(engine,queue,parent,lambda sid:None)
    gid=parent["id"]+"-T1"
    store=TaskStore(engine.settings.data_dir+"/audit")
    t=store.create(gid,"task 1",acceptance=["evidence 1"],evidence_required=False)
    store.update(gid,t.task_id,status="in_progress")
    store.update(gid,t.task_id,status="done")
    assert plan_goal_gate.dispatch_completion_reason(engine.settings.data_dir+"/audit",gid)=="plan_task_evidence_missing"
