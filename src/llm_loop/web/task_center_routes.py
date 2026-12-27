"""Task center read endpoints; mounted behind the existing Web auth dependency."""
from contextlib import AbstractContextManager, nullcontext, suppress
from pathlib import Path
from typing import Annotated, cast

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from llm_loop.introspection.task_center_projection import (
    goal_recovery_projection,
    list_task_center_goals,
    task_center_goal_detail,
)
from llm_loop.web.plan_dispatch import (
    confirm_plan,
    confirm_plan_auto,
    eligible_session,
    enabled,
    scope_binding,
    scope_token,
)
from llm_loop.web.short_router import MAX_OBJECTIVE, MAX_SESSIONS, RouterError, plan_goal

router = APIRouter(prefix="/api/v1/task-center")


def _scope(request: Request):
    engine = request.app.state.engine
    store = engine.session
    root = str(store.root)
    workspace = (str(getattr(engine, "workspace_root", "")), getattr(engine, "_workspace_epoch", None))
    audit = Path(engine.settings.data_dir) / "audit"
    return engine, store, root, workspace, audit


def _check_scope(engine, store, root, workspace):
    if engine.session is not store or str(store.root) != root or (str(getattr(engine, "workspace_root", "")), getattr(engine, "_workspace_epoch", None)) != workspace:
        raise HTTPException(409, "workspace_changed_retry")


def _allowed(store):
    # Same current-workspace display boundary as GET /sessions; no client IDs.
    return {m.session_id for m in store.list_sessions(include_archived=False, display_only=True)}


@router.get("/goals")
def goals(request: Request, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=50), status: str = "all"):
    engine, store, root, workspace, audit = _scope(request)
    try:
        result = list_task_center_goals(audit, allowed_session_ids=_allowed(store), plan_scope=scope_binding(engine) if enabled(engine) else None, offset=offset, limit=limit, status=status)
    except ValueError as exc:
        raise HTTPException(400, "invalid_goal_page") from exc
    _check_scope(engine, store, root, workspace)
    return result


@router.get("/goals/{goal_id}")
def goal_detail(goal_id: str, request: Request):
    engine, store, root, workspace, audit = _scope(request)
    try:
        queue = (getattr(request.app.state,"human_turn_queues",None) or {}).get(str(audit.parent.resolve()))
        result = task_center_goal_detail(audit, goal_id, allowed_session_ids=_allowed(store), plan_scope=scope_binding(engine) if enabled(engine) else None,queue=queue,event_store=getattr(engine,"_event_store",None))
    except ValueError as exc:
        raise HTTPException(400, "invalid_goal_id") from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(503, "goal_detail_unavailable") from exc
    _check_scope(engine, store, root, workspace)
    if result is None:
        raise HTTPException(404, "goal_not_found")
    return result


@router.get("/goals/{goal_id}/recovery-projection")
def goal_recovery(goal_id: str, request: Request):
    """V13 candidate display endpoint (default OFF at the projection layer)."""
    engine, store, root, workspace, audit = _scope(request)
    try:
        result = goal_recovery_projection(audit, goal_id, allowed_session_ids=_allowed(store))
    except ValueError as exc:
        reason = str(exc.args[0] if exc.args else exc)
        if reason == "invalid goal id":
            raise HTTPException(400, "invalid_goal_id") from exc
        raise HTTPException(503, "recovery_projection_disabled") from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(503, "recovery_projection_unavailable") from exc
    _check_scope(engine, store, root, workspace)
    if result is None:
        raise HTTPException(404, "goal_not_found")
    return result


class GoalPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=1, max_length=MAX_OBJECTIVE)
    session_ids: list[str] = Field(min_length=1, max_length=MAX_SESSIONS)


def _router_pool(engine):
    pool = getattr(engine, "llm_pool", None)
    return pool if callable(getattr(pool, "role_client_snapshot", None)) else None


@router.get("/planner/status")
def planner_status(request: Request):
    engine = request.app.state.engine
    pool = _router_pool(engine)
    result = {"available": bool(pool and pool.role_candidates("router")), "manual_available":False, "mode": "confirmable_preview"}
    if enabled(engine):
        with engine.workspace_snapshot(), suppress(ValueError):
            result.update(manual_available=True,scope_token=scope_token(engine))
    return result


@router.post("/planner/preview")
def planner_preview(body: GoalPlanRequest, request: Request):
    # This authenticated human-facing endpoint is read/plan-only. It never
    # impersonates the token-protected coordinator dispatch authority.
    engine, store, root, workspace, _ = _scope(request)
    if not body.objective.strip():
        raise HTTPException(422, "empty_objective")
    pool = _router_pool(engine)
    if pool is None:
        raise HTTPException(503, "router_disabled")
    allowed = _allowed(store)
    if len(set(body.session_ids)) != len(body.session_ids) or not set(body.session_ids) <= allowed:
        raise HTTPException(409, "invalid_session_scope")
    sessions = []
    for sid in body.session_ids:
        meta = store.get_meta(sid)
        if not eligible_session(meta):
            raise HTTPException(409, "invalid_session_scope")
        sessions.append((sid, str(getattr(meta, "title", "") or "")))
    _check_scope(engine, store, root, workspace)
    try:
        result = plan_goal(pool, body.objective, sessions)
    except RouterError as exc:
        raise HTTPException(409 if exc.code == "router_busy" else 503,
                            {"code": exc.code, "attempts": exc.attempts}) from exc
    snapshot = getattr(engine,"workspace_snapshot",None)
    # The engine snapshot contract returns a context manager; legacy stubs may omit it.
    with cast(AbstractContextManager[object], snapshot()) if callable(snapshot) else nullcontext():
        _check_scope(engine, store, root, workspace)
        if _router_pool(engine) is not pool or any(not eligible_session(store.get_meta(sid)) for sid in body.session_ids):
            raise HTTPException(409, "router_scope_changed")
        if callable(snapshot):
            # Unbound legacy preview is read-only.
            with suppress(ValueError):
                result["scope_token"] = scope_token(engine)
    return result


class PlanTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^T[1-9][0-9]{0,5}$")
    title: str = Field(min_length=1,max_length=160)
    instruction: str = Field(min_length=1,max_length=1200)
    acceptance: list[Annotated[str,Field(min_length=1,max_length=300)]] = Field(min_length=1,max_length=4)
    depends_on: list[Annotated[str,Field(pattern=r"^T[1-9][0-9]{0,5}$")]]
    target_session: str = Field(min_length=1,max_length=128)


class PlanConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    objective: str = Field(min_length=1, max_length=MAX_OBJECTIVE)
    tasks: list[PlanTaskRequest] = Field(min_length=1)
    scope_token: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post("/planner/confirm")
def planner_confirm(body: PlanConfirmRequest, request: Request):
    from llm_loop.web.queue_recovery import task_admission_barrier
    engine = request.app.state.engine
    if not callable(getattr(engine,"workspace_snapshot",None)):
        raise HTTPException(503,"workspace_snapshot_unavailable")
    with engine.workspace_snapshot():
        try:
            parent = confirm_plan(engine,body.operation_id,body.objective,[t.model_dump() for t in body.tasks],body.scope_token)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (OSError,RuntimeError) as exc:
            raise HTTPException(503,"plan_confirmation_unconfirmed_retry_same_operation") from exc
    # Durable receipt first. The existing background tick performs all child
    # creation and dispatch, without holding up the user's request.
    result = {"state":"confirmed", "goal_id":parent["id"], "goal_status":parent["status"]}
    if parent["status"] != "active":
        return result
    if task_admission_barrier(str(engine.settings.data_dir),"web_queue_dispatch") is not None:
        return {**result,"dispatch":{"state":"hold","reason":"admission_barrier"}}
    fallback = getattr(request.app.state,"queue_server_fallback",None)
    poke = getattr(fallback,"poke_plan",None)
    try:
        wake = bool(poke()) if callable(poke) else False
    except Exception:
        wake = False
    return {**result,"dispatch":{"state":"pending","wake_requested":wake}}


class PlanConfirmAutoRequest(PlanConfirmRequest):
    session_id: str = Field(min_length=1, max_length=128)


@router.post("/planner/confirm-auto")
def planner_confirm_auto(body: PlanConfirmAutoRequest, request: Request):
    """RULE-AI-39：有效 mandate+envelope.super_agent.auto_confirm_plan 下自动确认计划；
    仍复用 confirm_plan 的 workspace_snapshot/scope_token/validate_plan 校验。"""
    from llm_loop.web.queue_recovery import task_admission_barrier
    engine = request.app.state.engine
    if not callable(getattr(engine,"workspace_snapshot",None)):
        raise HTTPException(503,"workspace_snapshot_unavailable")
    with engine.workspace_snapshot():
        try:
            parent = confirm_plan_auto(
                engine, body.operation_id, body.objective,
                [t.model_dump() for t in body.tasks], body.scope_token,
                session_id=body.session_id,
            )
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (OSError,RuntimeError) as exc:
            raise HTTPException(503,"plan_confirmation_unconfirmed_retry_same_operation") from exc
    result = {"state":"confirmed", "goal_id":parent["id"], "goal_status":parent["status"]}
    if parent["status"] != "active":
        return result
    if task_admission_barrier(str(engine.settings.data_dir),"web_queue_dispatch") is not None:
        return {**result,"dispatch":{"state":"hold","reason":"admission_barrier"}}
    fallback = getattr(request.app.state,"queue_server_fallback",None)
    poke = getattr(fallback,"poke_plan",None)
    try:
        wake = bool(poke()) if callable(poke) else False
    except Exception:
        wake = False
    return {**result,"dispatch":{"state":"pending","wake_requested":wake}}


class CoordinationStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=12000)


class CoordinationResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=128)
    action: str = Field(pattern=r"^(confirm|resume)$")
    evidence: str = Field(default="", max_length=2000)


def _coordination_queue(request, engine):
    queue = (getattr(request.app.state, "human_turn_queues", None) or {}).get(str(Path(engine.settings.data_dir).resolve()))
    if queue is None:
        raise HTTPException(503, "coordination_queue_unavailable")
    return queue


def _coordination_target(engine, sid):
    if sid not in _allowed(engine.session) or not eligible_session(engine.session.get_meta(sid)):
        raise HTTPException(409, "invalid_session_scope")


@router.get("/coordination")
def coordination_cases(request: Request, session_id: str = ""):
    engine = request.app.state.engine
    with engine.workspace_snapshot():
        allowed = _allowed(engine.session)
        if session_id and session_id not in allowed:
            raise HTTPException(404, "coordination_session_unavailable")
        rows = _coordination_queue(request, engine).coordination_cases(scope_binding(engine)["workspace"], session_id=session_id)
        return {"cases": [r for r in rows if r["session_id"] in allowed]}


@router.post("/coordination")
def coordination_start(body: CoordinationStartRequest, request: Request):
    engine = request.app.state.engine
    with engine.workspace_snapshot():
        _coordination_target(engine, body.session_id)
        try:
            case = _coordination_queue(request, engine).start_coordination(body.case_id, body.session_id, body.message.strip())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPException(503, "coordination_unconfirmed_retry_same_id") from exc
    fallback = getattr(request.app.state, "queue_server_fallback", None)
    poke = getattr(fallback, "poke_session", None)
    if callable(poke):
        # Durable queue tick remains authoritative.
        with suppress(Exception):
            poke(body.session_id)
    return case


@router.post("/coordination/{case_id}/resolve")
def coordination_resolve(case_id: str, body: CoordinationResolveRequest, request: Request):
    engine = request.app.state.engine
    with engine.workspace_snapshot():
        _coordination_target(engine, body.session_id)
        try:
            return _coordination_queue(request, engine).resolve_coordination(case_id, body.session_id, action=body.action, evidence=body.evidence)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPException(503, "coordination_resolution_unconfirmed") from exc
