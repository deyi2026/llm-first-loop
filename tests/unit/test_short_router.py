import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.llm.client import LLMResponse
from llm_loop.llm.errors import LLMHTTPError
from llm_loop.web import short_router as sr
from llm_loop.web.task_center_routes import router


def task(i=1, target="S1", deps=None):
    return {"id": f"T{i}", "title": f"task {i}", "instruction": "read only", "acceptance": ["evidence"], "depends_on": deps or [], "target": target}


def raw(*tasks):
    return json.dumps({"tasks": list(tasks)})


def test_plan_strict_dag_and_aliases():
    tasks = sr.validate_plan(raw(task(), task(2, "S2"), task(3, "S1", ["T1", "T2"])), {"S1":"a", "S2":"b"})
    assert [t["target_session"] for t in tasks] == ["a", "b", "a"]
    assert tasks[-1]["depends_on"] == ["T1", "T2"]


@pytest.mark.parametrize("payload", [raw(task(target="foreign")), raw(task(deps=["T1"])), raw(task(2)), raw(task(),task(2,deps=["T1","T1"])), raw({**task(),"approved":True}), '{"tasks":[],"tasks":[]}', raw({**task(),"acceptance":[]}), raw(*[task(i) for i in range(1,10)])])
def test_reject_invalid_plan(payload):
    with pytest.raises(sr.RouterError, match="invalid_plan"):
        sr.validate_plan(payload,{"S1":"a"})


def pool(*refs):
    return SimpleNamespace(role_client_snapshot=lambda role: tuple((ref,ref) for ref in refs), role_candidates=lambda role: list(refs))


def test_fallback_only_configured_candidates_and_no_tools(monkeypatch):
    seen=[]
    def call(client,messages,timeout):
        seen.append(client)
        assert 0<timeout<=15
        assert "secret-session-id" not in json.dumps(messages)
        if len(seen)==1:
            raise LLMHTTPError("busy",status_code=429,provider_code="1305")
        return LLMResponse(content=raw(task()),tool_calls=[],observed_model="actual-backup")
    monkeypatch.setattr(sr,"_call",call)
    result=sr.plan_goal(pool("a/first","b/backup","c/third"),"goal",[("secret-session-id","label")])
    assert seen==["a/first","b/backup"]
    assert result["state"]=="preview" and result["tasks"][0]["target_session"]=="secret-session-id"
    assert result["attempts"][0]["status_code"]==429
    assert result["attempts"][1]["observed_model"]=="actual-backup"


def test_missing_role_busy_and_nonretryable(monkeypatch):
    with pytest.raises(sr.RouterError,match="router_role_unconfigured"):
        sr.plan_goal(pool(),"goal",[("a","label")])
    assert sr._slots.acquire(blocking=False)
    try:
        with pytest.raises(sr.RouterError,match="router_busy"):
            sr.plan_goal(pool("a/b"),"goal",[("a","label")])
    finally:
        sr._slots.release()
    calls=[]
    def call(*args):
        calls.append(args[0])
        raise LLMHTTPError("auth",status_code=401)
    monkeypatch.setattr(sr,"_call",call)
    with pytest.raises(sr.RouterError,match="router_provider_error"):
        sr.plan_goal(pool("a/b","c/d"),"goal",[("a","label")])
    assert calls==["a/b"]


def test_reject_tool_calls_and_truncation(monkeypatch):
    for resp in [LLMResponse(content=raw(task()),tool_calls=[object()]),LLMResponse(content=raw(task()),tool_calls=[],truncated=True)]:
        monkeypatch.setattr(sr,"_call",lambda *a, resp=resp:resp)
        with pytest.raises(sr.RouterError,match="invalid_plan"):
            sr.plan_goal(pool("a/b"),"goal",[("a","label")])


def test_http_scope_role_and_epoch(tmp_path,monkeypatch):
    metas={"a":SimpleNamespace(session_id="a",status="active",origin_channel="web",title="A"),"b":SimpleNamespace(session_id="b",status="active",origin_channel="cli",title="B")}
    store=SimpleNamespace(root=tmp_path,list_sessions=lambda **kw:list(metas.values()),get_meta=metas.get)
    settings=SimpleNamespace(data_dir=tmp_path,coordinator_light_role="orchestrator",coordinator_light_token="configured")
    engine=SimpleNamespace(session=store,workspace_root=str(tmp_path),_workspace_epoch=1,settings=settings,llm_pool=pool("a/b"))
    app=FastAPI()
    app.state.engine=engine
    app.include_router(router)
    client=TestClient(app)
    url="/api/v1/task-center/planner/preview"
    assert client.get("/api/v1/task-center/planner/status").json()["available"]
    for ids in [["foreign"],["b"],["a","a"]]:
        assert client.post(url,json={"objective":"goal","session_ids":ids}).status_code==409
    monkeypatch.setattr(sr,"_call",lambda *a:LLMResponse(content=raw(task()),tool_calls=[]))
    assert client.post(url,json={"objective":"goal","session_ids":["a"]}).json()["state"]=="preview"
    def switch(*args):
        engine._workspace_epoch+=2
        return LLMResponse(content=raw(task()),tool_calls=[])
    monkeypatch.setattr(sr,"_call",switch)
    assert client.post(url,json={"objective":"goal","session_ids":["a"]}).status_code==409
    settings.coordinator_light_token=""
    settings.coordinator_light_role=""
    assert client.get("/api/v1/task-center/planner/status").json()["available"]
    engine.llm_pool=pool()
    assert not client.get("/api/v1/task-center/planner/status").json()["available"]
    assert client.post(url,json={"objective":"goal","session_ids":["a"]}).status_code==503


def test_bounded_client_isolated_transport(monkeypatch):
    from llm_loop.llm.client import LLMClient
    client=LLMClient(api_key="test",base_url="https://router.invalid/v1",model="test",max_tokens=9000,max_retries=3,retry_disconnect=2,overload_retry_max=4)
    seen=[]
    def stream(self,messages,tools,**kw):
        assert self is not client and self._client is not client._client
        assert self.max_tokens==2048 and self.max_retries==self.retry_disconnect==self.overload_retry_max==0
        assert tools==[] and kw["timeout_s"]<=15
        seen.append(self)
        if False:
            yield None
        return LLMResponse(content=raw(task()),tool_calls=[])
    monkeypatch.setattr(LLMClient,"chat_stream",stream)
    try:
        assert sr._call(client,[],5).content==raw(task())
        assert client.max_tokens==9000 and client.max_retries==3 and client.overload_retry_max==4
        assert seen[0]._client.is_closed and not client._client.is_closed
    finally:
        client.close()


def test_late_response_not_accepted(monkeypatch):
    times=iter([0,0,0,16,16,16,16])
    monkeypatch.setattr(sr.time,"monotonic",lambda:next(times))
    monkeypatch.setattr(sr,"_call",lambda *a:LLMResponse(content=raw(task()),tool_calls=[]))
    with pytest.raises(sr.RouterError,match="router_budget_exceeded"):
        sr.plan_goal(pool("a/b"),"goal",[("a","label")])
