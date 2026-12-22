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
    # 确定性锁定 15s 预算语义（env/受管 dotenv 读取链不在本用例覆盖面内）。
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 15.0)
    seen=[]
    def call(client,messages,timeout):
        seen.append(client)
        assert 0<timeout<=15  # 429 立即换候选：替补拿到剩余预算（≤总预算）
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
    metas={"a":SimpleNamespace(session_id="a",status="active",origin_channel="web",title="A"),"b":SimpleNamespace(session_id="b",status="active",origin_channel="cli",title="B"),"c":SimpleNamespace(session_id="c",status="active",origin_channel="diagnostic",title="C")}
    store=SimpleNamespace(root=tmp_path,list_sessions=lambda **kw:list(metas.values()),get_meta=metas.get)
    settings=SimpleNamespace(data_dir=tmp_path,coordinator_light_role="orchestrator",coordinator_light_token="configured")
    engine=SimpleNamespace(session=store,workspace_root=str(tmp_path),_workspace_epoch=1,settings=settings,llm_pool=pool("a/b"))
    app=FastAPI()
    app.state.engine=engine
    app.include_router(router)
    client=TestClient(app)
    url="/api/v1/task-center/planner/preview"
    assert client.get("/api/v1/task-center/planner/status").json()["available"]
    for ids in [["foreign"],["c"],["a","a"]]:
        assert client.post(url,json={"objective":"goal","session_ids":ids}).status_code==409
    monkeypatch.setattr(sr,"_call",lambda *a:LLMResponse(content=raw(task()),tool_calls=[]))
    assert client.post(url,json={"objective":"goal","session_ids":["a"]}).json()["state"]=="preview"
    assert client.post(url,json={"objective":"goal","session_ids":["b"]}).json()["state"]=="preview"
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
    # 确定性锁定 15s 预算语义；16s 完成即迟到（预算耗尽）。
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 15.0)
    times=iter([0,0,0,16,16,16,16])
    monkeypatch.setattr(sr.time,"monotonic",lambda:next(times))
    monkeypatch.setattr(sr,"_call",lambda *a:LLMResponse(content=raw(task()),tool_calls=[]))
    with pytest.raises(sr.RouterError,match="router_budget_exceeded"):
        sr.plan_goal(pool("a/b"),"goal",[("a","label")])


def test_slice_timeout_falls_back_within_budget(monkeypatch):
    """P0-A：候选1 切片内超时 → 为替补保留预算并换候选；替补在总预算内成功。"""
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 15.0)
    monkeypatch.setattr(sr, "MAX_ATTEMPTS", 2)
    times=iter([0,0,0,3,3,3,3.5,3.5,3.5,3.5,3.5,3.5])
    calls=[]
    def call(client,messages,timeout):
        calls.append((client,round(timeout,1)))
        if len(calls)==1:
            raise sr.RouterError("router_budget_exceeded")  # _call 的 deadline 映射
        return LLMResponse(content=raw(task()),tool_calls=[],observed_model="backup")
    monkeypatch.setattr(sr.time,"monotonic",lambda:next(times))
    monkeypatch.setattr(sr,"_call",call)
    result=sr.plan_goal(pool("a/first","b/backup"),"goal",[("a","label")])
    assert result["state"]=="preview"
    assert result["attempts"][0]["result"]=="router_budget_exceeded" and result["attempts"][-1]["result"]=="planned"
    assert calls[0][1]<=10.0 and calls[1][1]>=5.0


def test_all_candidates_slice_timeout_yields_router_unavailable(monkeypatch):
    """候选间等分后仍全部切片超时（总预算未耗尽但候选耗尽）→ router_unavailable。"""
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 45.0)
    monkeypatch.setattr(sr, "MAX_ATTEMPTS", 3)
    calls=[]
    def call(client,messages,timeout):
        calls.append(client)
        raise sr.RouterError("router_budget_exceeded")
    times=iter([0]*40)
    monkeypatch.setattr(sr.time,"monotonic",lambda:next(times))
    monkeypatch.setattr(sr,"_call",call)
    with pytest.raises(sr.RouterError,match="router_unavailable"):
        sr.plan_goal(pool("a","b","c"),"goal",[("a","label")])
    assert calls==["a","b","c"]


def test_first_slice_timeout_with_budget_exhausted_terminates(monkeypatch):
    """候选1 超时且总预算已耗尽 → 终止（不无限换候选）。"""
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 10.0)
    monkeypatch.setattr(sr, "MAX_ATTEMPTS", 2)
    calls=[]
    def call(client,messages,timeout):
        calls.append(client)
        raise sr.RouterError("router_budget_exceeded")
    times=iter([0,0,0]+[16]*30)
    monkeypatch.setattr(sr.time,"monotonic",lambda:next(times))
    monkeypatch.setattr(sr,"_call",call)
    with pytest.raises(sr.RouterError,match="router_budget_exceeded"):
        sr.plan_goal(pool("a/b"),"goal",[("a","label")])
    assert calls==["a/b"]


def test_unexpected_tool_calls_do_not_retry(monkeypatch):
    """Tool-free contract violations are not eligible for fallback."""
    calls=[]
    def call(client,messages,timeout):
        calls.append(client)
        return LLMResponse(content=raw(task()),tool_calls=[object()],observed_model="m")
    monkeypatch.setattr(sr.time,"monotonic",lambda:0)
    monkeypatch.setattr(sr,"_call",call)
    with pytest.raises(sr.RouterError,match="invalid_plan"):
        sr.plan_goal(pool("a/first","b/backup"),"goal",[("a","label")])
    assert calls==["a/first"]


@pytest.mark.parametrize("content,reason", [("not json", "invalid_json"),
    (raw(task(target="foreign")), "invalid_task_id_or_target"),
    (raw(task(deps=["T1"])), "invalid_dependencies"),
    (raw({**task(), "acceptance": []}), "invalid_acceptance")])
def test_invalid_preview_falls_back_only_to_configured_candidate(monkeypatch, content, reason):
    monkeypatch.setattr(sr, "_resolve_budget_s", lambda: 15.0)
    calls = []
    def call(client, messages, timeout):
        calls.append(client)
        assert 0 < timeout <= 15
        return LLMResponse(content=content if len(calls) == 1 else raw(task()), tool_calls=[])
    monkeypatch.setattr(sr, "_call", call)
    result = sr.plan_goal(pool("a/first", "b/backup", "c/unused"), "goal", [("a", "label")])
    assert calls == ["a/first", "b/backup"]
    assert result["attempts"][0]["reason"] == reason
    assert result["attempts"][1]["result"] == "planned"
    assert result["tasks"][0]["target_session"] == "a"


def test_all_invalid_previews_remain_rejected(monkeypatch):
    monkeypatch.setattr(sr, "_call", lambda *a: LLMResponse(content="not json", tool_calls=[]))
    with pytest.raises(sr.RouterError, match="invalid_plan") as exc:
        sr.plan_goal(pool("a/first", "b/backup", "c/unused"), "goal", [("a", "label")])
    assert len(exc.value.attempts) == 2
    assert all(a["reason"] == "invalid_json" for a in exc.value.attempts)


def test_truncated_preview_uses_backup(monkeypatch):
    replies = iter([LLMResponse(content=raw(task()), tool_calls=[], truncated=True),
                    LLMResponse(content=raw(task()), tool_calls=[])])
    monkeypatch.setattr(sr, "_call", lambda *a: next(replies))
    result = sr.plan_goal(pool("a/first", "b/backup"), "goal", [("a", "label")])
    assert result["attempts"][0]["reason"] == "truncated_response"
    assert result["attempts"][1]["result"] == "planned"


def test_budget_clamped_to_hard_cap(monkeypatch):
    """配置超过硬上限时 _resolve_budget_s 夹紧到 120s（有界规划不变量）。

    受管 dotenv 定位由 LFL_ENV_FILE/LFL_RUNTIME_ROOT 决定；测试进程可能带着
    会话 env，先清空定位变量回到 process-env 语义再断言。
    """
    monkeypatch.setenv("LFL_ENV_FILE", "")
    monkeypatch.setenv("LFL_RUNTIME_ROOT", "")
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "500")
    assert sr._resolve_budget_s() == 120.0
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "not-a-number")
    assert sr._resolve_budget_s() == 45.0
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "inf")
    assert sr._resolve_budget_s() == 45.0
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "7.7")
    assert sr._resolve_budget_s() == 7.7


def test_budget_unreadable_managed_config_uses_bounded_default(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("LFL_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "120")
    assert sr._resolve_budget_s() == 45.0
    assert "Router budget config unreadable" in caplog.text


def test_budget_managed_config_hot_reload(tmp_path, monkeypatch):
    env = tmp_path / "router.env"
    monkeypatch.setenv("LFL_ENV_FILE", str(env))
    monkeypatch.setenv("LFL_ROUTER_BUDGET_S", "120")
    env.write_text("LFL_ROUTER_BUDGET_S=12\n")
    assert sr._resolve_budget_s() == 12.0
    env.write_text("LFL_ROUTER_BUDGET_S=500\n")
    assert sr._resolve_budget_s() == 120.0
    env.write_text("")
    assert sr._resolve_budget_s() == 45.0
