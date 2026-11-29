"""Web V2 product surfaces expose mechanical facts and explicit user actions only."""

from __future__ import annotations

from fastapi.testclient import TestClient

from llm_loop.event_log.store import EventStore
from llm_loop.tools.builtin.job_registry import JobRegistry
from llm_loop.web import build_app


class _KillableProc:
    stdout = None
    stderr = None

    def __init__(self) -> None:
        self.terminated = False
        self.returncode = 0

    def terminate(self) -> None:
        self.terminated = True

    def wait(self) -> int:
        return self.returncode


def _client(engine) -> TestClient:
    return TestClient(build_app(engine=engine))


def test_job_web_surface_is_owner_scoped_and_explicit_kill(
    build_test_engine, monkeypatch
) -> None:
    engine, _ = build_test_engine([])
    sid = engine.session.create()
    other_sid = engine.session.create()
    reg = JobRegistry(event_store=None)
    JobRegistry._instance = reg
    proc = _KillableProc()
    job_id = reg.create(proc, "sleep-like", session_id=sid)
    reg.create(_KillableProc(), "other", session_id=other_sid)
    client = _client(engine)

    listed = client.get(f"/api/v1/sessions/{sid}/jobs")
    assert listed.status_code == 200
    jobs = listed.json()["jobs"]
    assert [row["job_id"] for row in jobs] == [job_id]
    assert "workspace_root" not in jobs[0]

    # Cross-session kill must never succeed: ownership is hard-scoped.
    cross = client.post(f"/api/v1/sessions/{other_sid}/jobs/{job_id}/kill")
    assert cross.status_code == 409
    assert proc.terminated is False

    killed = client.post(f"/api/v1/sessions/{sid}/jobs/{job_id}/kill")
    assert killed.status_code == 200
    assert proc.terminated is True
    second = client.post(f"/api/v1/sessions/{sid}/jobs/{job_id}/kill")
    assert second.status_code == 409


def test_continuity_status_never_returns_model_text_or_reasoning(
    build_test_engine, tmp_path
) -> None:
    engine, _ = build_test_engine([])
    sid = engine.session.create()
    events = EventStore(tmp_path / "events", enabled=True)
    engine.session._event_store = events
    events.append(sid, "request.meta", {"model": "m"})
    events.append(
        sid,
        "llm.partial_checkpoint",
        {
            "provider": "provider-a",
            "model": "model-a",
            "text_tail": "SECRET TEXT",
            "reasoning_tail": "SECRET REASONING",
            "text_chars": 11,
            "reasoning_chars": 16,
            "partial_sha256": "a" * 64,
        },
    )

    resp = _client(engine).get(f"/api/v1/sessions/{sid}/continuity")
    assert resp.status_code == 200
    body = resp.json()
    assert body["open"] is True
    assert body["provider"] == "provider-a"
    assert body["model"] == "model-a"
    assert body["text_chars"] == 11
    assert body["reasoning_chars"] == 16
    serialized = resp.text
    assert "SECRET TEXT" not in serialized
    assert "SECRET REASONING" not in serialized


def test_continuity_status_uses_hot_event_snapshot(
    build_test_engine, tmp_path, monkeypatch
) -> None:
    engine, _ = build_test_engine([])
    sid = engine.session.create()
    events = EventStore(tmp_path / "events-cache", enabled=True)
    engine.session._event_store = events
    events.append(sid, "request.meta", {"model": "m"})
    assert events.read_cached(sid)

    def _no_full_replay(_sid: str):
        raise AssertionError("continuity polling must not full-replay a hot EventStore")

    monkeypatch.setattr(events, "read", _no_full_replay)
    resp = _client(engine).get(f"/api/v1/sessions/{sid}/continuity")
    assert resp.status_code == 200
    assert resp.json()["available"] is True


def test_jobs_status_uses_hot_event_snapshot(
    build_test_engine, tmp_path, monkeypatch
) -> None:
    engine, _ = build_test_engine([])
    sid = engine.session.create()
    events = EventStore(tmp_path / "jobs-cache", enabled=True)
    engine.session._event_store = events
    reg = JobRegistry(event_store=events)
    JobRegistry._instance = reg
    job_id = reg.create(_KillableProc(), "sleep-like", session_id=sid)
    assert events.read_cached(sid)

    def _no_full_replay(_sid: str):
        raise AssertionError("jobs polling must not full-replay a hot EventStore")

    monkeypatch.setattr(events, "read", _no_full_replay)
    resp = _client(engine).get(f"/api/v1/sessions/{sid}/jobs")
    assert resp.status_code == 200
    assert [row["job_id"] for row in resp.json()["jobs"]] == [job_id]


def test_capability_manifest_reflects_registered_routes(build_test_engine) -> None:
    engine, _ = build_test_engine([])
    resp = _client(engine).get("/api/v1/capabilities")
    assert resp.status_code == 200
    caps = resp.json()["capabilities"]
    for key in ("attachments", "fsTree", "pin", "archive", "delete", "fork", "feedback", "jobs", "continuity", "providerAdmin"):
        assert caps.get(key) is True


def test_capability_manifest_reports_false_when_route_missing(build_test_engine) -> None:
    from llm_loop.web import routes as routes_mod

    engine, _ = build_test_engine([])
    original = routes_mod._CAPABILITY_ROUTES["jobs"]
    routes_mod._CAPABILITY_ROUTES["jobs"] = (("GET", "/api/v1/definitely/not/registered"),)
    try:
        caps = _client(engine).get("/api/v1/capabilities").json()["capabilities"]
        assert caps["jobs"] is False
        assert caps["attachments"] is True
    finally:
        routes_mod._CAPABILITY_ROUTES["jobs"] = original


def test_continuity_poll_eight_sessions_reuses_scalar_projection(
    build_test_engine, tmp_path, monkeypatch
) -> None:
    engine, _ = build_test_engine([])
    events = EventStore(tmp_path / "continuity-eight", enabled=True)
    engine.session._event_store = events
    sessions = [engine.session.create() for _ in range(8)]
    for sid in sessions:
        events.append(sid, "request.meta", {"model": "m"})
        events.append(sid, "llm.partial_checkpoint", {"text_chars": 1})
    original = events.read_continuity_events_for_display
    calls = []

    def counted(sid):
        calls.append(sid)
        return original(sid)

    monkeypatch.setattr(events, "read_continuity_events_for_display", counted)
    client = _client(engine)
    for _ in range(3):
        for sid in sessions:
            response = client.get(f"/api/v1/sessions/{sid}/continuity")
            assert response.status_code == 200 and response.json()["open"] is True
    assert calls == sessions
    events.append(sessions[0], "run.end", {})
    assert client.get(f"/api/v1/sessions/{sessions[0]}/continuity").json()["open"] is False
    assert calls == [*sessions, sessions[0]]


def test_continuity_mechanical_cache_excludes_payloads_and_bounds_rows(
    build_test_engine, tmp_path, monkeypatch
) -> None:
    from llm_loop.web import continuity_view
    from llm_loop.web.session_stats_cache import continuity_projection_for_engine

    engine, _ = build_test_engine([])
    events = EventStore(tmp_path / "continuity-mechanical", enabled=True)
    engine.session._event_store = events
    sid = engine.session.create()
    events.append(sid, "request.meta", {"model": "m"})
    calls = []

    def projected(*args, **kwargs):
        calls.append(1)
        return {
            "tool_executions": [
                {"execution_id": str(i), "round": i, "tool_call_id": "call",
                 "tool_name": "test", "state": "started_outcome_unknown",
                 "auto_reexecuted": False, "output": "private payload"}
                for i in range(12)
            ],
            "external_executions": [
                {"job_id": "job", "executor": "test", "state": "launched_without_terminal",
                 "cancel_requested": False, "auto_reclaim": False, "output": {"large": "payload"}}
            ],
            "unexpected": {"payload": "must not retain"},
        }

    monkeypatch.setattr(continuity_view, "open_execution_facts", projected)
    client = _client(engine)
    first = client.get(f"/api/v1/sessions/{sid}/continuity").json()
    second = client.get(f"/api/v1/sessions/{sid}/continuity").json()
    assert first == second and calls == [1]
    mechanical = first["mechanical_execution"]
    assert set(mechanical) == {"tool_executions", "external_executions"}
    assert len(mechanical["tool_executions"]) == 8
    assert mechanical["tool_executions"][0]["execution_id"] == "4"
    assert all("output" not in row for rows in mechanical.values() for row in rows)
    cached = continuity_projection_for_engine(engine).get_valid(engine, sid)
    assert cached is not None and cached["mechanical_execution"] == mechanical
