from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.introspection.goal import GoalStore
from llm_loop.web.task_center_routes import router


def test_goal_http_scope_and_detail(tmp_path):
    own = GoalStore(tmp_path / "audit").create("own", session_id="s1")
    foreign = GoalStore(tmp_path / "audit").create("foreign", session_id="s2")
    store = SimpleNamespace(root=tmp_path / "sessions", list_sessions=lambda **kw: [SimpleNamespace(session_id="s1")])
    app = FastAPI()
    app.state.engine = SimpleNamespace(session=store, workspace_root=str(tmp_path), settings=SimpleNamespace(data_dir=tmp_path))
    app.include_router(router)
    client = TestClient(app)
    page = client.get("/api/v1/task-center/goals").json()
    assert [g["goal_id"] for g in page["goals"]] == [own.id]
    assert client.get(f"/api/v1/task-center/goals/{own.id}").status_code == 200
    assert client.get(f"/api/v1/task-center/goals/{foreign.id}").status_code == 404
    assert client.get("/api/v1/task-center/goals?limit=51").status_code == 422


def test_goal_http_workspace_epoch_switch_rejected(tmp_path):
    GoalStore(tmp_path / "audit").create("own", session_id="s1")
    engine = SimpleNamespace(workspace_root=str(tmp_path), _workspace_epoch=1, settings=SimpleNamespace(data_dir=tmp_path))
    def switch(**kw):
        engine._workspace_epoch += 2  # ABA: same root, changed epoch
        return [SimpleNamespace(session_id="s1")]
    engine.session = SimpleNamespace(root=tmp_path / "sessions", list_sessions=switch)
    app = FastAPI()
    app.state.engine = engine
    app.include_router(router)
    assert TestClient(app).get("/api/v1/task-center/goals").status_code == 409
