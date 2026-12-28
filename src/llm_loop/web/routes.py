"""Web 路由（M36 薄壳适配器）。

仅经 request.app.state.engine 访问核心引擎，不复制核心逻辑。
对话路径唯一执行入口 = engine.run。
"""

import asyncio
import hashlib
import json
import logging
import os
import queue
import re
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, File, Query, Request, UploadFile
from fastapi.responses import (
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, Field

from llm_loop.core.loop.runner import (
    QueuedIngressDurabilityError,
    RunGenerationMismatchError,
    SessionBusyError,
    WorkspaceAdmissionBusyError,
)
from llm_loop.core.session import (
    SessionExternalResourceBusyError,
    SessionMutationBusyError,
    web_shareable_ingress,
)
from llm_loop.feedback.honesty import (
    append_feedback,
    session_deleted_message,
    session_not_found_message,
)
from llm_loop.knowledge_score.ledger import KnowledgeScoreLedger
from llm_loop.knowledge_score.pending import scan_pending
from llm_loop.knowledge_score.runner import read_runner_state
from llm_loop.methods.learning_journal import LearningJournal
from llm_loop.runtime.admission_barrier import (
    ServiceAdmissionBarrier,
    task_admission_barrier,
)
from llm_loop.security_guard import sensitive_path_reason
from llm_loop.timekeeping import system_local_now
from llm_loop.workspace.artifacts import ArtifactError, WorkspaceArtifactStore
from llm_loop.workspace.store import (
    WorkspaceBusyError,
    WorkspaceChangedError,
    WorkspaceNotAllowedError,
    WorkspacePathUnavailableError,
    WorkspacePersistenceError,
)

from .attachment_admission import (
    AdmittedImage,
    AttachmentAdmissionError,
    AttachmentLimits,
    admit_image,
    attachment_limits,
    enforce_message_limits,
    looks_like_image,
    orientation_applied_bytes,
    sanitize_display_name,
)
from .attachments import AttachmentError, AttachmentStore, AttachmentTooLargeError
from .attachments import workspace_scope as attachment_workspace_scope
from .auth import (
    WebSessionStore,
    auth_required,
    request_authenticated,
    request_is_trusted_local,
    session_cookie_value,
)
from .coordination_routes import router as coordination_board_router
from .human_turn_queue import (
    ESCALATION_RESUME_ORIGIN,
    ApprovalInterjectError,
    HumanTurnQueue,
    QueuePersistError,
    coordinator_claim_callback,
)
from .local_runtime_admin import router as local_runtime_router
from .provider_routes import router as provider_admin_router
from .schemas import (
    ChatCancelRequest,
    ChatRequest,
    ChatResponse,
    ContinuationRecheckRequest,
    ContinuationSettleRequest,
    ErrorResponse,
    EvolutionReviewRequest,
    FeedbackRequest,
    HistoryPreviewRef,
    MessageItem,
    NotificationSettleRequest,
    QueueCancelRequest,
    QueueDispatchRequest,
    QueueEnqueueRequest,
    QueueInterjectRequest,
    QueueReleaseRequest,
    SessionListResponse,
    SessionMessagesResponse,
    SessionMetaItem,
    SessionModelRequest,
    UploadRequest,
    UploadResponse,
    WorkspaceAttachmentImportRequest,
    WorkspaceRequest,
    WorkspaceSwitchRequest,
)
from .task_budget_canary import choose_signed_web_canary
from .upload_handlers import (
    SUPPORTED_IMAGE_EXTS,
    file_ext,
    process_upload,
    validate_upload,
    validate_upload_b64_size,
)
from .video_routes import router as video_router

logger = logging.getLogger(__name__)

router = APIRouter()

router.include_router(provider_admin_router)
router.include_router(local_runtime_router)
router.include_router(video_router)
router.include_router(coordination_board_router)
# SA-LIGHT-COORDINATOR-P0-LIVE-WIRING：轻量主统筹真实 HTTP 入口（可信双开关
# fail-closed，未配置=端点 403 语义整体关闭，普通聊天与既有部署零影响）。
def _build_coordinator_router():
    """coordinator_light router 装配（依赖注入断环 R9-P2-06a）：queue/poke 由
    本模块供给，coordinator_light 不反向 import routes——消除
    coordinator_light<->preview_routes<->routes runtime 环（恒 0 终态）."""
    from llm_loop.web.coordinator_light import build_coordinator_light_router

    def _queue_from(request: Request):
        # lambda/函数体延迟绑定：模块加载期 _human_turn_queue 尚未定义
        #（定义在下方 216 行区），端点调用时才解析
        return _human_turn_queue(request)

    def _poke_from(request: Request):
        return lambda sid: _poke_queue_fallback(request, sid)

    return build_coordinator_light_router(queue_from=_queue_from, poke_from=_poke_from)


router.include_router(_build_coordinator_router())


def _attachment_store(engine: Any) -> AttachmentStore:
    data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
    return AttachmentStore(data_dir)


_BARRIER_QUEUE_CAP = 20


def _service_restart_barrier(
    request: Request, task_kind: str
) -> ServiceAdmissionBarrier | None:
    """§8.2 消息准入屏障（只读）：本任务声明的依赖服务是否有重启屏障.

    依赖范围来自 ``TASK_ADMISSION_DEPENDENCIES`` 闭表（缺口②统一注册表），
    调用点不再各自指定服务名。读失败 fail-open（可用性优先，日志告警）：
    屏障目录不存在是常态路径，物理性不可读属运行异常，由状态视图/CLI 兜
    底，不在消息热路径炸服务。
    """
    engine = _engine_from(request)
    data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
    try:
        return task_admission_barrier(Path(data_dir).expanduser(), task_kind)
    except KeyError:
        raise  # 编码错误：未登记的任务种类必须当场暴露
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning("service admission barrier check failed (fail-open): %s", exc)
        return None


def _log_barrier_rejection(request: Request, task_kind: str, barrier: ServiceAdmissionBarrier) -> None:
    """R3(P7): 准入拒绝 append-only 留痕（fail-open，不阻断回执路径）.

    07:49 用户撞屏障窗口期只收到排队回执、actions 目录零痕迹——审计
    线完全缺失。只在实际拒绝/排队的边界调用，不在轮询探测处调用。
    """
    try:
        from llm_loop.runtime.admission_barrier import log_admission_rejection

        engine = _engine_from(request)
        data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
        log_admission_rejection(
            Path(data_dir).expanduser(), task_kind, barrier, source="web"
        )
    except Exception:  # noqa: BLE001 — 审计失败不影响消息路径
        logger.debug("barrier rejection audit failed", exc_info=True)


def _barrier_queued_response(
    request: Request,
    session_id: str,
    message: str,
    barrier: ServiceAdmissionBarrier,
    *,
    task_kind: str = "",
    status_code: int = 202,
    extra: dict | None = None,
) -> Response:
    """屏障期排队回执（§8.2-2/§8.2-5）：durable 入队 + 带操作号的回执.

    容量上限 _BARRIER_QUEUE_CAP：超限拒绝（显式 queue_full 回执），
    不静默丢弃、不无界堆积。与 /chat/queue 同冻结事实字段。
    """
    if task_kind:
        _log_barrier_rejection(request, task_kind, barrier)
    hq = _human_turn_queue(request)
    active = hq.list_active(session_id)
    if sum(1 for it in active if it.get("status") == "queued") >= _BARRIER_QUEUE_CAP:
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "queue_full",
                "detail": (
                    "服务重启窗口中且排队已达上限（"
                    f"{_BARRIER_QUEUE_CAP} 条）；请稍后重试或重新发送。"
                ),
                "restart_barrier": barrier.to_view(),
            },
        )
    # SPEC-20260923-queue-recovery：承诺"恢复后自动继续"的地方打上机械来源
    # 标记（origin=barrier_window + 操作号）——恢复重排只认标记项，不解析文本。
    item = hq.enqueue(
        session_id,
        message,
        origin="barrier_window",
        origin_operation_id=str(barrier.operation_id or ""),
    )
    content = {
        "queued": True,
        "queue_id": item["queue_id"],
        "item": item,
        "restart_barrier": barrier.to_view(),
        "detail": (
            "服务重启窗口中（操作 "
            f"{barrier.operation_id}）：消息已持久化排队，恢复后自动继续。"
        ),
    }
    if extra:
        content.update(extra)
    return UTF8JSONResponse(status_code=status_code, content=content)


def _queue_workspace_options(engine: Any) -> dict:
    """M0 workspace 绑定的队列构造选项（web 生产装配与请求侧惰性构造同源）.

    - workspace_scope：进程归属工作区根（engine.workspace_root），enqueue
      盖章用；空 → 遗留行为（不盖章、不过滤、不注入 resolver）。
    - legacy_scope_resolver：升级前无盖章条目的归属证明——复用 SessionStore
      既有 identity owner 机制（_identity_owner_for_background_read）：
      durable owner 记录或唯一 legacy owner → 分区 id → WorkspaceStore 反查
      workspace path；未知/多归属/历史占用/删除（异常）→ None（fail-closed
      HOLD，快照端点经 hold_reason 查询，留人工恢复）。
    """
    scope = str(getattr(engine, "workspace_root", "") or "") or None
    if not scope:
        return {}
    session_store = getattr(engine, "session", None)
    workspace_store = getattr(engine, "workspace_store", None)
    # 二审 P2-1 记录（SA-REVIEW-FIX-20261125）：identity owner 解析复用
    # SessionStore 既有私有方法 `_identity_owner_for_background_read`（设计
    # §9 曾建议公开只读 facade；SessionStore 属共享文件，本 lane 不扩面改
    # 动其他 owner 正在演进的模块，改以 getattr 防御 + 本记录承接）。脆弱性
    # 已被 fail-closed 契约兜底：方法缺失/改名/移动时 owner_fn=None 或调用
    # 抛错 → resolver 返回 None → legacy 条目一律 HOLD（queue_hold_legacy_
    # owner_unresolved），绝不产生错误派发；人工恢复路径不受影响。
    owner_fn = getattr(session_store, "_identity_owner_for_background_read", None)
    ws_get = getattr(workspace_store, "get", None)

    def _legacy_scope_resolver(session_id: str) -> str | None:
        if not callable(owner_fn):
            return None
        try:
            owner = str(owner_fn(str(session_id)) or "")
        except Exception:  # noqa: BLE001 — 未知/多归属/历史占用/删除：证明失败即 HOLD
            return None
        if not owner or owner == ".":
            return None  # legacy flat 分区无法映射到具体 workspace 根
        if callable(ws_get):
            try:
                ws = ws_get(owner)
            except Exception:  # noqa: BLE001
                return None
            if ws is not None and getattr(ws, "path", ""):
                return str(getattr(ws, "path", ""))
        return None

    def _scope_provider() -> tuple[str | None, int | None]:
        """SA-SCOPE-HOTFIX-20261125：实时读引擎当前工作区（workspace 切换
        即时生效，队列单例不冻结动态 workspace——根治实机 q_c8a77451fdfb/
        q_a26bb24ce757 错章 EVO worktree 缺陷）。engine.workspace_root 由
        引擎在切换提交时更新；epoch 随切换递增，仅供入队记账（审计/追溯，
        不作领取阻断）。调用方应在 engine.workspace_snapshot 内调用保证
        scope/epoch 原子一致。"""
        return (
            str(getattr(engine, "workspace_root", "") or "") or None,
            getattr(engine, "_workspace_epoch", None),
        )

    return {
        "workspace_scope": scope,  # 兼容字段：provider 缺席时的退化值
        "scope_provider": _scope_provider,
        "legacy_scope_resolver": _legacy_scope_resolver,
    }


def _human_turn_queue(request: Request) -> HumanTurnQueue:
    """Human Turn 队列单例（按 data_dir 缓存在 app.state；JSON 落盘为 durable 事实）."""
    engine = _engine_from(request)
    data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
    key = str(Path(data_dir).expanduser().resolve())
    store = getattr(request.app.state, "human_turn_queues", None)
    if store is None:
        store = {}
        request.app.state.human_turn_queues = store
    q = store.get(key)
    if q is None:
        q = HumanTurnQueue(
            data_dir,
            claim_state_probe=lambda sid, qid: _queue_claim_state(engine, sid, qid),
            # M0 workspace 绑定：惰性构造与生产装配同源同构造（盖章+legacy 证明）
            **_queue_workspace_options(engine),
        )
        store[key] = q
    # V12-P0-529-B3：把唯一队列实例绑定到 engine（D 侧 engine.overload_handoff_queue）。
    # 已有不同实例时拒绝绑定（fail-closed：不静默换账本、不产生双账本）。
    from llm_loop.web.overload_handoff import bind_overload_handoff_queue

    bind_overload_handoff_queue(engine, q)
    return q


def _done_continuation_notice(engine: Any, request: Request, session_id: str) -> str | None:
    """done 回执的最新接续状态（同会话/同目标/同代次；无可靠信息返回 None）.

    历史答复保持原样；该状态只在 done 回执/独立状态条展示，合并进下一条消息的
    注释而不改写已生成的回答正文。
    """
    try:
        from llm_loop.web.autonomy_runtime import projection

        row = projection(engine, _human_turn_queue(request), session_id)
        if not isinstance(row, dict):
            return None
        notice = str(row.get("notice") or "").strip()
        return notice or None
    except Exception:  # noqa: BLE001 — 展示附加信息失败不阻断 done 回执
        return None


def _poke_queue_fallback(request: Request, session_id: str) -> bool:
    """M1 事件唤醒挂点（SA-M1M3-20261125-1236，fail-open）：入队/run 终态后
    请兜底线程即时派发该目标，不等 15s tick + 60s min_age（正常空闲路径
    P95≤5s，兜底不再是正常路径）。fallback 未装配（测试注入引擎路径）或
    唤醒队列满时静默跳过——条目已持久，tick 兜底不丢。
    返回值（SA-LIVE-RECEIPT-AUTHORITY）：True=poke 实际入唤醒队列（accepted）；
    False=未装配/满丢/异常——调用方可区分真实唤醒事实，不虚报（此前恒 None，
    bool() 恒 False 无法区分）。
    二审 P2-3 装配核对（SA-REVIEW-FIX-20261125）：生产装配点在
    web/__init__.py serve 流程（app.state.queue_server_fallback =
    QueueServerFallback(...) 预置后 start()），与请求侧共享同一实例；测试
    注入引擎的 build_app 路径不装配属既有契约，fail-open 时 M1 ≤5s 目标
    如实退化为 15s tick + 60s min_age 兜底口径（不虚称达标）。"""
    fb = getattr(request.app.state, "queue_server_fallback", None)
    poke = getattr(fb, "poke_session", None)
    if callable(poke):
        try:
            return bool(poke(session_id))
        except Exception:  # noqa: BLE001 - 唤醒失败不影响请求响应与队列事实
            logger.debug("queue fallback poke failed: sid=%s", session_id[:8])
            return False
    return False


def _queue_terminal_callback(
    queue_store: HumanTurnQueue,
    session_id: str,
    queue_id: str,
    request: Request,
) -> Callable[[str, str | None], None]:
    """run 终态→队列事实回写回调（chat_stream 外层与其内嵌 event_stream 生成器
    共用同一回调实例；event_stream 是 chat_stream 的内嵌函数、非独立模块级
    函数——其重构随 chat_stream 同一 hunk 生效，基线 event_stream=191 即此口径）.

    语义与原内嵌闭包逐行等价：not_started 原子回滚 release（保持 FIFO 队位），
    其余 mark_terminal 终态回写；M1 事件唤醒——run 终态=会话空闲事件，同会话
    还有排队项时经 poke 即时派发下一条（fail-open，满丢由 tick 兜底），不等
    15s tick + 60s min_age。派发仍走 dispatch_claim 单一原子裁决（严格 FIFO：
    在途队首不越过、scope 队首阻断）。
    """

    def _on_terminal(status: str, run_error: str | None = None) -> None:
        if status == "not_started":
            queue_store.release(session_id, queue_id)
        else:
            queue_store.mark_terminal(session_id, queue_id, status, run_error)
        _poke_queue_fallback(request, session_id)

    return _on_terminal


def _queue_run_callbacks(request, store, claim, session_id, queue_id, before_start):
    if not queue_id or store is None or claim is None:
        return before_start, None
    return (
        coordinator_claim_callback(store, claim, before_start),
        _queue_terminal_callback(store, session_id, str(queue_id), request),
    )


def _queue_claim_state(engine: Any, session_id: str, queue_id: str) -> str:
    """Resolve one stale claim from formal run + EventStore facts only."""
    runner = getattr(engine, "runner", None)
    try:
        if runner is not None and (
            bool(runner.is_running(session_id)) or bool(runner.is_sync_active(session_id))
        ):
            return "active"
    except Exception:  # noqa: BLE001 - uncertainty is never replay authority
        return "unknown"

    # Cross-process whole-run lease is the formal activity truth. A shared management
    # lease can be acquired only when no exclusive run lease is active.
    try:
        with engine.session.management_lease(session_id):
            pass
    except SessionMutationBusyError:
        return "active"
    except Exception:  # noqa: BLE001 - lock uncertainty fails closed
        return "unknown"

    store = getattr(engine, "_event_store", None)
    if store is None or getattr(store, "enabled", False) is False:
        return "unknown"
    try:
        events = getattr(store, "read_cached", store.read)(session_id)
        if int(getattr(store, "last_read_skipped", 0) or 0) > 0:
            return "unknown"
    except Exception:  # noqa: BLE001 - corrupt/unreadable evidence cannot authorize replay
        return "unknown"

    matches: list[tuple[int, Any]] = []
    for pos, event in enumerate(events):
        if str(getattr(event, "type", "")) != "message.appended":
            continue
        payload = getattr(event, "payload", {}) or {}
        metadata = payload.get("metadata") if isinstance(payload, dict) else None
        if (
            isinstance(metadata, dict)
            and str(metadata.get("human_turn_queue_id") or "") == queue_id
            and str(payload.get("role") or "") == "user"
        ):
            matches.append((pos, event))
    if not matches:
        # Queued runs fail closed before any LLM/tool call when this exact ingress event
        # cannot be persisted; absence is therefore proof that execution never crossed
        # the queued-human durable boundary.
        return "not_started"
    if len(matches) != 1:
        return "unknown"

    start_pos = matches[0][0]
    for event in events[start_pos + 1 :]:
        event_type = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", {}) or {}
        if event_type == "run.end":
            return "completed" if str(payload.get("reason") or "") == "completed" else "failed"
        if event_type == "message.appended" and isinstance(payload, dict):
            md = payload.get("metadata")
            if (
                str(payload.get("role") or "") == "user"
                and isinstance(md, dict)
                and not bool(md.get("program_origin"))
                and not bool(md.get("ingress_delegated"))
            ):
                # A later genuine human turn before a run.end makes correlation
                # ambiguous; never guess which run the later terminal belongs to.
                return "unknown"
    return "ingress_open"


def _queue_claim_matches(
    payload: ChatRequest, claimed: dict[str, Any], attachment_facts: list[dict[str, Any]]
) -> bool:
    """Exact mechanical handoff check: queue_id cannot authorize different request bytes.

    Realtime 视觉证据 facts（``kind=realtime_visual_evidence``）由服务端在 commit
    sink enqueue 时冻结；浏览器 relay 无法重建它们（无 ``ref``），正式请求只带
    普通上传附件。因此本比对只要求**普通上传 facts** 全等；冻结的 realtime
    facts 一律以服务端存储值为 run 输入（见 chat_stream），不信任客户端补传。
    """
    payload_refs = [str(getattr(ref, "ref", "") or "") for ref in payload.attachments]
    frozen_refs = [
        str(ref.get("ref") or "")
        for ref in claimed.get("attachments", [])
        if isinstance(ref, dict)
    ]
    ordinary_facts = [
        fact
        for fact in claimed.get("attachment_facts") or []
        if not _is_realtime_visual_fact(fact)
    ]
    return bool(
        str(claimed.get("message") or "") == payload.message
        and frozen_refs == payload_refs
        and ordinary_facts == list(attachment_facts)
        and (claimed.get("model") or None) == (payload.model or None)
        and bool(claimed.get("model_change", False)) == bool(payload.model_change)
        and (claimed.get("reasoning_effort") or None) == (payload.reasoning_effort or None)
        and str(claimed.get("reasoning_mode") or "auto") == str(payload.reasoning_mode or "auto")
    )


def _is_realtime_visual_fact(fact: object) -> bool:
    """服务端冻结的 realtime 视觉证据注记（web/__init__ commit sink 产生）。"""
    return isinstance(fact, dict) and str(fact.get("kind") or "") == "realtime_visual_evidence"


def _frozen_realtime_visual_facts(claimed: dict[str, Any]) -> list[dict[str, Any]]:
    """领取项中冻结的 realtime 视觉证据 facts（仅服务端存储值，客户端不可注入）。"""
    return [
        fact
        for fact in claimed.get("attachment_facts") or []
        if _is_realtime_visual_fact(fact)
    ]


def _current_attachment_workspace_scope(engine: Any) -> str:
    return attachment_workspace_scope(getattr(engine, "workspace_root", "") or None)


class WorkspaceFileAccessError(Exception):
    """`_resolve_workspace_file` 的统一拒绝信号（建议书 P1-3/S3-7）.

    携带状态码与响应体，端点层原样转 UTF8JSONResponse——新增调用方只需
    捕获本类即可获得同一套拒绝语义，不再各自散写判定。
    """

    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        super().__init__(str(payload.get("error", "workspace_file_error")))
        self.status_code = status_code
        self.payload = payload


def _resolve_workspace_file(engine: Any, raw_path: str) -> Path | None:
    """Resolve one ordinary file inside the current workspace (no escape).

    P1-3/S3-7 收口（所有调用方经异常自动生效）：
    - 工作区未配置（空/不可解析/不存在）→ 503 ``workspace_unconfigured``。
      此前空根回退项目根（parents[3]）会让未配置部署退化为"整个代码仓可读"，
      属 preview_routes 同类缺陷，这里根语义改为显式失败；
    - 路径含 NUL → 400 ``invalid_path``（S3-7：此前 ``embedded null byte``
      ValueError 逃逸为 500）；
    - 命中敏感名单（security_guard 单一事实源，模板 .env.example 等豁免）→
      403 ``sensitive_file_blocked``。判定先于越界/存在性：绝对路径
      ``~/.ssh/id_ed25519`` 与"敏感名 symlink 别名"同样拒绝，不给探测面；
    - 越界或非普通文件 → 维持返回 None（调用方 404 原语义不变）；
      resolve() 后做包含性检查，symlink 指向根外目标即在此被挡下。
    """
    raw_root = str(getattr(engine, "workspace_root", "") or "").strip()
    try:
        root = Path(raw_root).expanduser().resolve() if raw_root else None
    except (OSError, ValueError, RuntimeError):
        root = None
    if root is None or not root.is_dir():
        raise WorkspaceFileAccessError(
            503,
            {
                "error": "workspace_unconfigured",
                "detail": "当前工作区根未配置或不存在；文件读写面不可用，请先注册/切换工作区。",
            },
        )
    raw_text = str(raw_path or "")
    if "\x00" in raw_text:
        raise WorkspaceFileAccessError(
            400,
            {"error": "invalid_path", "detail": "路径包含 NUL 字节。"},
        )
    try:
        raw = Path(raw_text).expanduser()
        target = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    except (OSError, ValueError):
        return None
    # 敏感名判定同时看"用户给的路径"与"resolve 后真实目标"：前者挡
    # .env/id_rsa 这类名字，后者挡"敏感名只是 symlink 别名"的绕过。
    for candidate in (raw, target):
        reason = sensitive_path_reason(candidate)
        if reason is not None:
            raise WorkspaceFileAccessError(
                403,
                {
                    "error": "sensitive_file_blocked",
                    "reason": reason,
                    "detail": "敏感文件（凭据/密钥类名单命中）禁止经 Web 文件面读取或导入。",
                },
            )
    if not target.is_relative_to(root) or not target.is_file():
        return None
    return target


def _resolve_chat_attachment_facts(
    engine: Any, refs: list[Any], *, workspace_scope: str
) -> list[dict[str, Any]]:
    if not refs:
        return []
    store = _attachment_store(engine)
    facts: list[dict[str, Any]] = []
    for item in refs:
        ref = str(getattr(item, "ref", "") or "")
        record = store.resolve(ref, workspace_scope=workspace_scope, verify_content=True)
        facts.append(record.public_facts())
    return facts


def _persist_upload_response(
    engine: Any,
    *,
    workspace_scope: str,
    filename: str,
    data: bytes,
    response: UploadResponse,
    extracted_text: str | None = None,
    extraction_complete: bool | None = None,
    extraction_kind: str = "",
    page_count: int | None = None,
    pages_extracted: int | None = None,
) -> UploadResponse:
    excerpt_kind = ""
    if response.result_text:
        excerpt_kind = "vision_text" if response.content_type == "image" else "extracted_text"
    exact_text = response.result_text if extracted_text is None else str(extracted_text or "")
    if extraction_complete is None:
        # Vision text is a derived representation of durable image bytes, not a claim
        # that every source detail has been exhaustively recovered.
        exact_complete = bool(response.content_type != "image" and not response.truncated)
    else:
        exact_complete = bool(extraction_complete)
    if not extraction_kind and response.content_type == "image" and exact_text:
        extraction_kind = "vision_text"
    record = _attachment_store(engine).create(
        workspace_scope=workspace_scope,
        filename=filename,
        data=data,
        content_type=response.content_type,
        excerpt=response.result_text,
        excerpt_kind=excerpt_kind,
        extracted_text=exact_text,
        extraction_complete=exact_complete,
        extraction_kind=(extraction_kind or excerpt_kind),
        page_count=page_count,
        pages_extracted=pages_extracted,
    )
    return UploadResponse(
        source_filename=response.source_filename,
        content_type=response.content_type,
        status=response.status,
        result_text=response.result_text,
        detail=response.detail,
        truncated=response.truncated,
        attachment_ref=record.ref,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        excerpt=record.excerpt,
    )


def _result_fallback_receipt(result: Any) -> dict[str, str] | None:
    """Normalize optional LoopResult fallback facts; mocks/legacy results fail-open to None."""
    value = getattr(result, "fallback_receipt", None)
    if not isinstance(value, dict):
        return None
    return {str(k): str(v) for k, v in value.items()}


def _history_runtime_receipt_fields(message: Any) -> dict[str, Any]:
    """Project only the whitelisted UI receipt from provider-invisible message metadata."""
    metadata = getattr(message, "metadata", {})
    if not isinstance(metadata, dict):
        return {}
    raw = metadata.get("runtime_receipt")
    if not isinstance(raw, dict):
        return {}

    fields: dict[str, Any] = {}
    fallback = raw.get("fallback_receipt")
    if isinstance(fallback, dict):
        fields["fallback_receipt"] = {str(k): str(v) for k, v in fallback.items()}
    for key in ("reasoning_mode", "reasoning_control"):
        value = raw.get(key)
        if isinstance(value, str):
            fields[key] = value
    for key in ("reasoning_capable", "reasoning_supported", "reasoning_effective"):
        value = raw.get(key)
        if isinstance(value, bool):
            fields[key] = value
    reasoning_tokens = raw.get("reasoning_tokens")
    if isinstance(reasoning_tokens, int) and not isinstance(reasoning_tokens, bool):
        fields["reasoning_tokens"] = reasoning_tokens
    return fields

# EVO-20260818: 文件树/会话树 API（独立模块 fs_tree.py，安全边界+审计）
from llm_loop.web.file_routes import file_router  # noqa: E402
from llm_loop.web.fs_tree import fs_router  # noqa: E402 — 延迟导入防循环（与下方 approve 同模式）

router.include_router(fs_router)
router.include_router(file_router)

# EVO-20260818: web 演进审批（复用飞书 approval.py 状态机+幂等+flock 锁）
from llm_loop.feishu.approval import approve, reject  # noqa: E402

SERVICE_NAME = "llm-first-loop-web"
SERVICE_VERSION = "0.6.68"  # T7: 语义化版本；由版本一致性测试约束与 pyproject 同步


class UTF8JSONResponse(JSONResponse):
    """强制 UTF-8 声明：content-type 带 charset=utf-8，杜绝中文按默认编码（如 GBK）误解码."""

    media_type = "application/json; charset=utf-8"


# 出产物文件预览路由（对齐 DSH workspace-files/documentpreview）：独立模块，
# 在 UTF8JSONResponse 定义之后导入（preview_routes 顶部 from routes import 它）
from llm_loop.web.preview_routes import (  # noqa: E402 — 延迟导入防循环（与 fs_router 同模式）
    preview_router,
)

router.include_router(preview_router)


def _engine_from(request: Request) -> Any:
    """从 app.state 取单引擎实例（装配一次复用全部请求，不每请求重建）."""
    return request.app.state.engine


def _learning_status_journal(engine: Any) -> Any:
    journal = getattr(engine, "learning_journal", None)
    if isinstance(journal, LearningJournal):
        try:
            return journal.display_view()
        except Exception:  # noqa: BLE001 - preserve the endpoint's per-field degradation path
            logger.warning("learning status snapshot failed; falling back to live fields", exc_info=True)
    return journal


@router.get("/api/v1/learning/status")
def learning_status(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> Response:
    """Read-only Learning Plane observability without exposing hidden reasoning."""
    engine = _engine_from(request)
    journal = _learning_status_journal(engine)
    jobs = []
    # EVO-20261013-2: journal 读取失败仍 fail-open，但显式暴露降级信号（不再伪装成全 0/空）
    observability_errors: list[str] = []
    if journal is not None:
        try:
            for job in journal.recent_jobs(limit=limit):
                jobs.append(
                    {
                        "job_id": job.job_id,
                        "source_episode_ref": job.source_episode_ref,
                        "source_session_id": job.session_id,
                        "source_model": job.source_model,
                        "state": job.state,
                        "attempt": job.attempt,
                        "candidate_ref": job.candidate_ref or None,
                        "reason": job.reason or None,
                        "created_at": job.created_at,
                        "updated_at": job.updated_at or job.created_at,
                        "started_at": job.started_at or None,
                        "finished_at": job.finished_at or None,
                        # Only mechanical trigger facts are surfaced. Raw hidden reasoning is never stored here.
                        "trigger_facts": dict(job.trigger_facts or {}),
                    }
                )
        except Exception:  # noqa: BLE001 - observability must never break chat serving
            logger.warning("learning status journal read failed", exc_info=True)
            observability_errors.append("jobs")

    # 全历史口径（EVO 2026-09-24）：terminal 态单调累计（saved 不再随窗口滚动回退），
    # in-flight 态即当前在飞；count_states 不可得时 fail-open 回退窗口口径。
    counts: dict[str, int] = {}
    if journal is not None:
        try:
            counts = dict(journal.count_states())
        except Exception:  # noqa: BLE001 - observability must never break chat serving
            logger.warning("learning status count_states failed", exc_info=True)
            observability_errors.append("count_states")
    if not counts:
        for row in jobs:
            state = str(row.get("state") or "unknown")
            counts[state] = counts.get(state, 0) + 1

    settings = getattr(engine, "settings", None)
    data_dir = Path(getattr(settings, "data_dir", "./data")).expanduser()
    manifest_path = data_dir / "runtime" / "runtime_manifest.learning.json"
    worker: dict[str, Any] = {"running": False, "manifest_present": manifest_path.is_file()}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            pid = int(manifest.get("pid") or 0)
            running = False
            if pid > 0:
                try:
                    os.kill(pid, 0)
                    running = True
                except PermissionError:
                    # EPERM：进程存在但属主不同，不能据此判定未运行（EVO-20261013-2）
                    running = True
                except OSError:
                    running = False
            worker.update(
                {
                    "running": running,
                    "pid": pid or None,
                    "started_at": manifest.get("started_at"),
                    "git_head": manifest.get("git_head"),
                    "build": manifest.get("build_identity") or {},
                    "model_ref": manifest.get("model_ref"),
                    "provider_id": manifest.get("provider_id"),
                }
            )
        except Exception:  # noqa: BLE001
            worker["manifest_error"] = True

    # EVO-20261013 队列可观测性：排队数之外的三个显化维度——
    # ① 最老排队任务等待时长（积压严重度）② worker 准入状态心跳（为什么不动）
    # ③ requeue 原因统计（慢性抢占史）。全部只读、fail-open。
    oldest_queued: dict[str, Any] | None = None
    if journal is not None:
        try:
            oldest_queued = journal.oldest_queued()
        except Exception:  # noqa: BLE001 - observability must never break chat serving
            logger.warning("learning status oldest_queued failed", exc_info=True)
            observability_errors.append("oldest_queued")

    admission: dict[str, Any] = {"present": False}
    heartbeat_path = data_dir / "runtime" / "learning_admission.json"
    if heartbeat_path.is_file():
        try:
            heartbeat = json.loads(heartbeat_path.read_text(encoding="utf-8"))
            hb_ts = float(heartbeat.get("ts") or 0.0)
            admission = {
                "present": True,
                "state": str(heartbeat.get("state") or "unknown"),
                "reason": str(heartbeat.get("reason") or "") or None,
                "since": heartbeat.get("since"),
                "ts": heartbeat.get("ts"),
                "queued": int(heartbeat.get("queued") or 0),
                # 心跳新鲜度：worker 存活但 >60s 未刷新按 stale 呈现（不误判为阻塞）
                "age_seconds": round(max(0.0, time.time() - hb_ts), 1) if hb_ts else None,
                "stale": bool(hb_ts and (time.time() - hb_ts) > 60.0),
            }
        except Exception:  # noqa: BLE001
            admission = {"present": False, "parse_error": True}

    requeue_stats: dict[str, Any] = {}
    if journal is not None:
        try:
            requeue_stats = journal.requeue_stats()
        except Exception:  # noqa: BLE001 - observability must never break chat serving
            logger.warning("learning status requeue_stats failed", exc_info=True)
            observability_errors.append("requeue_stats")

    return JSONResponse(
        {
            "enabled": bool(getattr(settings, "learning_plane_enabled", False)),
            "producer_only": getattr(engine, "learning_plane", None) is None,
            "worker": worker,
            "counts": counts,
            "jobs": jobs,
            "oldest_queued": oldest_queued,
            "admission": admission,
            "requeue_stats": requeue_stats,
            "observability_errors": observability_errors,  # EVO-20261013-2: 降级信号，空列表=读取正常
        }
    )


def _evolution_store_from(engine: Any) -> Any | None:
    """解析 production EvolutionStore authority（factory.py 唯一装配位置）.

    修复（EVO-20260909 web 审批确认键无效）：真实引擎只在 correction_ctx 上持有 store，
    P6 起不再接受历史 ``engine.evolution_store`` 挂载作为审批写 authority。
    """
    ctx = getattr(engine, "correction_ctx", None)
    return getattr(ctx, "evolution_store", None)


# ---------- EVO-20261013 知识管理视图（经验/方法全生命周期） ----------


def _knowledge_stores(engine: Any) -> tuple[Any | None, Any | None]:
    """解析生产 ExperienceStore/MethodStore authority（factory 装配在 corrections registry）."""
    corrections = getattr(engine, "corrections", None)
    return (
        getattr(corrections, "_experience_store", None),
        getattr(corrections, "_method_store", None),
    )


_EXPERIENCE_LIFECYCLE_TARGETS = {
    # 与模型工具 run_refine_experience 的 action_map 完全一致（invalidate → invalid）
    "archive": "archived",
    "invalidate": "invalid",
    "restore": "active",
}


def _normalize_experience_ref(experience_ref: str) -> str:
    """Normalize public `experience:`/`.md` forms to the store's canonical stem."""
    value = str(experience_ref or "").strip()
    if value.startswith("experience:"):
        value = value.split(":", 1)[1].strip()
    if value.endswith(".md"):
        value = value[:-3]
    return value

_METHOD_TRANSITION_TARGETS = {
    "qualify": "qualified",
    "activate": "active",
    "hold": "hold",
    "invalidate": "invalidated",
    "retire": "retired",
    "reopen": "candidate",
}


@router.get("/api/v1/knowledge/experiences")
def knowledge_experiences(
    request: Request,
    query: str = Query(default=""),
    status: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
) -> Response:
    """经验库管理视图：全生命周期状态分组 + 列表（含 archived/invalidated，只读）."""
    engine = _engine_from(request)
    store, _ = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(
            status_code=503, content={"error": "experience_store_unavailable"}
        )
    try:
        view = store.catalog(query=query.strip(), limit=limit, status=status.strip())
    except Exception as exc:  # noqa: BLE001 - 管理视图不可得时如实 5xx
        logger.warning("knowledge experiences catalog failed: %s", type(exc).__name__, exc_info=True)
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "experience_catalog_failed", "detail": f"{type(exc).__name__}: {exc}"},
        )
    return UTF8JSONResponse(view)


@router.get("/api/v1/knowledge/experiences/{experience_id}")
def knowledge_experience_detail(request: Request, experience_id: str) -> Response:
    """单条经验详情：hydrated 卡 + 正文（只读，供管理页展开审阅）."""
    engine = _engine_from(request)
    store, _ = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(
            status_code=503, content={"error": "experience_store_unavailable"}
        )
    stem = _normalize_experience_ref(experience_id)
    if not stem:
        return UTF8JSONResponse(status_code=422, content={"error": "invalid_experience_id"})
    try:
        doc = store.get(stem)
    except Exception as exc:  # noqa: BLE001
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "experience_get_failed", "detail": f"{type(exc).__name__}: {exc}"},
        )
    if doc is None:
        return UTF8JSONResponse(status_code=404, content={"error": "experience_not_found"})
    record = store.to_hydrated_record(stem, doc)
    record["body"] = doc.body
    return UTF8JSONResponse(record)


@router.post("/api/v1/knowledge/experiences/{experience_id}/lifecycle")
def knowledge_experience_lifecycle(
    request: Request, experience_id: str, action: str = Query(default="")
) -> Response:
    """经验生命周期操作（人工管理权威）：archive/invalidate/restore.

    复用模型工具同一条 store.update_status 路径，状态语义与审计留痕一致；
    非法 action 显式 4xx，不静默吞错。
    """
    engine = _engine_from(request)
    store, _ = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(
            status_code=503, content={"error": "experience_store_unavailable"}
        )
    target = _EXPERIENCE_LIFECYCLE_TARGETS.get((action or "").strip().lower())
    if target is None:
        return UTF8JSONResponse(
            status_code=422,
            content={
                "error": "invalid_action",
                "detail": f"action must be one of {sorted(_EXPERIENCE_LIFECYCLE_TARGETS)}",
            },
        )
    stem = _normalize_experience_ref(experience_id)
    if not stem:
        return UTF8JSONResponse(status_code=422, content={"error": "invalid_experience_id"})
    try:
        updated = store.update_status(stem, target)
    except Exception as exc:  # noqa: BLE001 - store 拒绝/IO 失败如实上报
        logger.warning("knowledge experience lifecycle failed: %s", type(exc).__name__, exc_info=True)
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "experience_lifecycle_failed",
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
    if not updated:
        return UTF8JSONResponse(status_code=404, content={"error": "experience_not_found"})
    doc = store.get(stem)
    return UTF8JSONResponse(
        {
            "experience_id": stem,
            "action": (action or "").strip().lower(),
            "status": getattr(doc, "status", target),
        }
    )


@router.get("/api/v1/knowledge/methods")
def knowledge_methods(
    request: Request,
    query: str = Query(default=""),
    status: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
) -> Response:
    """方法库管理视图：全生命周期状态分组 + 列表（含 retired/invalidated，只读）."""
    engine = _engine_from(request)
    _, store = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(status_code=503, content={"error": "method_store_unavailable"})
    try:
        view = store.inventory(query=query.strip(), limit=limit, status=status.strip())
    except Exception as exc:  # noqa: BLE001 - 管理视图不可得时如实 5xx
        logger.warning("knowledge methods inventory failed: %s", type(exc).__name__, exc_info=True)
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "method_inventory_failed", "detail": f"{type(exc).__name__}: {exc}"},
        )
    return UTF8JSONResponse(view)


@router.get("/api/v1/knowledge/methods/{method_id}")
def knowledge_method_detail(request: Request, method_id: str) -> Response:
    """单条方法详情：hydrated 卡 + qualification/use 信号（只读，供管理页展开审阅）."""
    engine = _engine_from(request)
    _, store = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(status_code=503, content={"error": "method_store_unavailable"})
    if not method_id.startswith("method:"):
        method_id = f"method:{method_id}"
    try:
        record = store.get(method_id)
    except Exception as exc:  # noqa: BLE001
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "method_get_failed", "detail": f"{type(exc).__name__}: {exc}"},
        )
    if record is None:
        return UTF8JSONResponse(status_code=404, content={"error": "method_not_found"})
    hydrated = record.hydrated()
    store._attach_last_signal_age(hydrated, record)
    hydrated["qualification_entries"] = store.qualification_entries(method_id)
    hydrated["freshness"] = store.freshness(method_id)
    return UTF8JSONResponse(hydrated)


@router.post("/api/v1/knowledge/methods/{method_id}/transition")
def knowledge_method_transition(
    request: Request, method_id: str, transition: str = Query(default="")
) -> Response:
    """方法生命周期流转（人工管理权威）：qualify/activate/hold/invalidate/retire/reopen.

    复用模型工具同一 store.update_status 路径；qualify/activate 不设资格前置条件，
    invalidate/retire 仍需处置依据。状态不构成使用许可，非法流转如实返回 409。
    """
    engine = _engine_from(request)
    _, store = _knowledge_stores(engine)
    if store is None:
        return UTF8JSONResponse(status_code=503, content={"error": "method_store_unavailable"})
    target = _METHOD_TRANSITION_TARGETS.get((transition or "").strip().lower())
    if target is None:
        return UTF8JSONResponse(
            status_code=422,
            content={
                "error": "invalid_transition",
                "detail": f"transition must be one of {sorted(_METHOD_TRANSITION_TARGETS)}",
            },
        )
    if not method_id.startswith("method:"):
        method_id = f"method:{method_id}"
    try:
        store.update_status(method_id, target)
    except Exception as exc:  # noqa: BLE001 - 门禁拒绝/IO 失败如实上报
        logger.warning("knowledge method transition failed: %s", type(exc).__name__, exc_info=True)
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "method_transition_failed",
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
    record = store.get(method_id)
    return UTF8JSONResponse(
        {
            "method_id": method_id,
            "transition": (transition or "").strip().lower(),
            "status": getattr(record, "status", target),
        }
    )


def _web_data_dir(engine: Any) -> Path:
    """Resolve Web route storage from the already-resolved engine settings authority."""
    return Path(getattr(getattr(engine, "settings", None), "data_dir", "./data")).expanduser().resolve()


# ---------- 阶段2: 知识打分只读聚合视图（知识管理页徽标 + 打分明细页签） ----------

# 徽标摘要字段（sidecar schema knowledge-score-sidecar/v1 的展示投影）
_SCORE_SUMMARY_FIELDS = (
    "top_label",
    "top_level",
    "confidence",
    "expected",
    "p_evidence_sufficient",
    "scored_slots",
    "last_scored_at",
    "evidence_level",
    "scorer_model",
)


def _read_score_sidecars(cards_dir: Path) -> dict[str, dict]:
    """读取全部打分 sidecar（<data>/knowledge_scores/cards/*.json）→ ref → 徽标摘要.

    逐文件隔离：单份损坏（IO/JSON/UTF-8 解码失败、非对象、缺 ref）跳过该文件
    不整体失败，对齐阶段1逐卡隔离语义；目录不存在视为尚无 sidecar（空索引）。
    """
    summaries: dict[str, dict] = {}
    if not cards_dir.is_dir():
        return summaries
    for path in sorted(cards_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        # ValueError 涵盖 JSONDecodeError 与 UnicodeDecodeError（二进制损坏 sidecar）
        except (OSError, ValueError) as exc:
            logger.warning("score sidecar unreadable, skipped: %s: %s", path.name, exc)
            continue
        if not isinstance(payload, dict):
            logger.warning("score sidecar not an object, skipped: %s", path.name)
            continue
        ref = str(payload.get("ref") or "")
        if not ref:
            continue
        summaries[ref] = {field: payload.get(field) for field in _SCORE_SUMMARY_FIELDS}
    return summaries


@router.get("/api/v1/knowledge/scores")
def knowledge_scores_index(request: Request) -> Response:
    """知识打分只读聚合：ledger 明细（ts 倒序）+ 徽标索引（sidecar 优先）.

    只读端点：不调打分服务、不写任何文件。数据落点与 CLI
    scripts/knowledge_score.py 一致（<root>/data/knowledge_scores，web 侧由
    settings.data_dir 权威解析）；数据未产生（文件缺失或为空）返回空结构
    200 而非 5xx，读取异常（IO/解析）如实 500。
    """
    engine = _engine_from(request)
    scores_dir = _web_data_dir(engine) / "knowledge_scores"
    ledger = KnowledgeScoreLedger(scores_dir / "ledger.jsonl")
    try:
        entries = ledger.read()  # 旧→新；损坏行沿用账本扫描的跳过语义
        scores: dict[str, dict] = _read_score_sidecars(scores_dir / "cards")
    except Exception as exc:  # noqa: BLE001 - 管理视图不可得时如实 5xx
        logger.warning("knowledge scores aggregate failed: %s", type(exc).__name__, exc_info=True)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "knowledge_scores_failed",
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
    for row in reversed(entries):  # 新→旧、先见者胜出 → 无 sidecar 的 ref 取 ledger 最新一条成功行
        ref = str(row.get("ref") or "")
        if not ref or ref in scores:
            continue
        if not str(row.get("top_label") or ""):
            continue  # error 行无打分结果（top_label 为空），不进徽标索引
        scores[ref] = {
            "top_label": row.get("top_label"),
            "top_level": row.get("top_level"),
            "confidence": row.get("confidence"),
            "expected": row.get("expected"),
            "p_evidence_sufficient": row.get("p_evidence_sufficient"),
            "scored_slots": 1,  # ledger 行即单 slot 打分；累计值只有 sidecar 才有
            "last_scored_at": row.get("ts"),
            "evidence_level": "",
            "scorer_model": row.get("scorer_model"),
        }
    ledger_rows = [
        {
            "ledger_seq": row.get("ledger_seq"),
            "ref": row.get("ref"),
            "kind": row.get("kind"),
            "adopted": row.get("adopted"),
            "top_label": row.get("top_label"),
            "top_level": row.get("top_level"),
            "confidence": row.get("confidence"),
            "expected": row.get("expected"),
            "p_evidence_sufficient": row.get("p_evidence_sufficient"),
            "decision_reported": row.get("decision_reported"),
            "error": row.get("error"),
            "ts": row.get("ts"),
            "scorer_model": row.get("scorer_model"),
        }
        for row in entries
    ]
    ledger_rows.sort(key=lambda r: (str(r.get("ts") or ""), r.get("ledger_seq") or 0), reverse=True)
    root = scores_dir.parent.parent
    try:
        pending: int | None = len(scan_pending(root, limit=None))
        pending_error = None
    except Exception as exc:  # noqa: BLE001 - 待办统计失败不拖垮已可读的打分明细
        pending = None
        pending_error = f"{type(exc).__name__}: {exc}"
        logger.warning("knowledge scores pending count failed: %s", pending_error)
    return UTF8JSONResponse(
        {
            "count": len(entries),
            "scores": scores,
            "ledger": ledger_rows,
            "pending": pending,
            "pending_error": pending_error,
            "runner": read_runner_state(root),
        }
    )


# TASK-005: 受管服务 desired/live/stable 身份视图（与 service_control 工具同一 composer 单一数据源）
from llm_loop.runtime.service_control import (  # noqa: E402
    ManagedServiceDeploymentStore,
    compose_service_identity_view,
)


@router.get("/api/v1/services/status")
def services_status(request: Request) -> Response:
    """Read-only managed-service identity view: desired vs live vs stable."""
    store = ManagedServiceDeploymentStore(_web_data_dir(_engine_from(request)))
    try:
        view = compose_service_identity_view(store)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("services status compose failed: %s: %s", type(exc).__name__, exc)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "service_status_unavailable",
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
    return UTF8JSONResponse(view)


_locks_guard = threading.Lock()
_LOCK_TIMEOUT_S = 30
_SSE_QUEUE_TIMEOUT_S = 15  # 后台 run 订阅队列 get 超时（防御；正常 run 必有 done/error 终态）
# P2-3(2026-08-15，审计发现)：会话锁表上限（LRU 淘汰空闲锁；dict 保序即插入序）
_SESSION_LOCKS_MAX = 1024


def _get_session_lock(request: Request, session_id: str) -> threading.Lock | None:
    """T5.1: 获取会话级并发锁（未启用返回 None，向后兼容，spec.md 5.4.1）.

    P2-3: LRU 上限 _SESSION_LOCKS_MAX——触碰移至末尾，超限时淘汰最旧空闲锁
    （locked 的跳过，防互斥失效；极端全 locked 时允许超限增长并 debug 如实记录）。
    """
    locks = getattr(request.app.state, "session_locks", None)
    if locks is None:
        return None
    with _locks_guard:
        lock = locks.get(session_id)
        if lock is not None:
            locks[session_id] = locks.pop(session_id)  # 移至末尾（LRU 触碰）
            return lock
        lock = threading.Lock()
        locks[session_id] = lock
        while len(locks) > _SESSION_LOCKS_MAX:
            oldest_sid = next(iter(locks))
            oldest = locks[oldest_sid]
            if oldest.locked():
                # 找下一个空闲候选；全部持锁则容忍超限（如实记录，不破坏互斥）
                idle = next((s for s, lk in locks.items() if not lk.locked()), None)
                if idle is None:
                    logger.debug("会话锁表超限且全部持锁，容忍增长: %d", len(locks))
                    break
                oldest_sid = idle
            del locks[oldest_sid]
        return lock


def _web_session_reusable_meta(meta: Any | None) -> bool:
    """Mechanical ingress sharing boundary for Web session adoption.

    Web may continue every intrinsic human ingress channel (Web/Feishu/CLI/WeCom).
    Test-harness/eval/unknown provenance stays rejected; legacy sessions without a
    durable first-ingress fact fall back to the historical top-level channel.
    """

    if meta is None:
        return False
    return web_shareable_ingress(
        str(getattr(meta, "origin_channel", "") or ""),
        str(getattr(meta, "channel", "") or ""),
    )


def _web_session_reusable(engine: Any, session_id: str) -> bool:
    try:
        return _web_session_reusable_meta(engine.session.get_meta(session_id))
    except Exception:  # noqa: BLE001 - reuse check fails closed; caller can create a clean Web session
        return False


def _session_ingress_mismatch_response(session_id: str) -> Response:
    return UTF8JSONResponse(
        status_code=409,
        content={
            "error": "session_ingress_mismatch",
            "detail": (
                f"会话 {session_id} 的首个人类入口不在可共享范围（Web/飞书/CLI/企业微信），"
                "或来源无法判定（如测试/评测入口）；Web 未发送任何内容。请新建 Web 会话。"
            ),
        },
    )


def _resolve_session_id_locked(engine: Any, request: Request, explicit_sid: str | None) -> str:
    """P2-3: 会话解析原子段（模块级 guard 内完成，闭合"无 sid 并发首聊双建会话"竞态）.

    guard 内：无 sid 时 get_shared→create→set_shared 原子完成（并发请求必共享同一会话）；
    锁对象获取由调用方随后经 `_get_session_lock`（幂等落表 + LRU）完成。
    """
    del request  # 解析只涉引擎会话存储；锁表由 _get_session_lock 管
    with _locks_guard:
        if explicit_sid is not None:
            return explicit_sid
        # 跨端共享当前会话：无 session_id 时复用共享当前（Web/飞书同一上下文）；
        # 无共享或共享会话已删则新建并设为共享当前
        shared = engine.session.get_shared_current()
        if shared is not None and _web_session_reusable(engine, shared):
            return shared
        session_id = engine.session.create()
        engine.session.set_shared_current(session_id)
        return session_id


@router.post(
    "/api/v1/chat",
    response_model=ChatResponse,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def chat(
    payload: ChatRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ChatResponse | Response:
    """同步对话端点：会话存在性检查 → engine.run 单一路径 → LoopResult 如实透传.

    M56：飞书来源会话在回复后经 background task 实时推送回飞书（不阻塞响应）。
    """
    engine = _engine_from(request)

    try:
        with engine.workspace_snapshot() as workspace_epoch:
            attachment_scope = _current_attachment_workspace_scope(engine)
            try:
                attachment_facts = _resolve_chat_attachment_facts(
                    engine, payload.attachments, workspace_scope=attachment_scope
                )
            except AttachmentError as exc:
                return UTF8JSONResponse(
                    status_code=400,
                    content={"error": "invalid_attachment", "detail": str(exc)},
                )
            if getattr(payload, "new_session", False):
                # schema 契约：new_session 与 session_id 同传时强制新建优先。
                # 显式模型选择属于本次 human turn，必须在 session.created 时就成为
                # 新会话 authority；只有本请求未显式选模型时才继承 shared_current。
                # 2026-10-13 加固：同传组合本身是前端状态异常（newSessionPending 与
                # 残留 currentSessionId 并存）的信号，打 warn 便于观测定位。
                if payload.session_id is not None:
                    logger.warning(
                        "chat new_session=true combined with session_id=%s "
                        "(frontend session-state anomaly signal; new_session wins)",
                        payload.session_id,
                    )
                session_id = _create_web_session(engine, payload.model)
                engine.session.set_shared_current(session_id)
            elif payload.session_id is not None:
                if not engine.session.exists(payload.session_id):
                    return UTF8JSONResponse(
                        status_code=404,
                        content={
                            "error": "session_not_found",
                            "detail": session_not_found_message(payload.session_id),
                        },
                    )
                if not _web_session_reusable(engine, payload.session_id):
                    return _session_ingress_mismatch_response(payload.session_id)
                session_id = payload.session_id
            else:
                session_id = _resolve_session_id_locked(engine, request, None)
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_busy", "detail": str(exc)},
        )

    # §8.2-2 消息准入屏障：重启 waiting 窗口内新消息只获持久化排队回执
    # （带操作号），不得立即成为新活跃 run。
    _barrier = _service_restart_barrier(request, "web_chat")
    if _barrier is not None:
        return _barrier_queued_response(
            request, session_id, payload.message, _barrier, task_kind="web_chat"
        )

    # The signed one-session positive Canary must run under the BackgroundRunner
    # Stop bridge, not this synchronous route's unbound Engine call.
    if getattr(getattr(request.app.state, "task_budget_web_canary", None), "session_id", None) == session_id:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "budget_canary_requires_stream", "detail": "受控预算验收会话只允许流式后台执行。"},
        )

    # T5.1: 会话级并发锁（同会话串行，不同会话并行，spec.md 5.4.1）
    lock = _get_session_lock(request, session_id)
    acquired = False
    if lock is not None and not lock.acquire(timeout=_LOCK_TIMEOUT_S):
        return UTF8JSONResponse(
            status_code=503,
            content={"error": "session_busy", "detail": "会话繁忙，请稍后重试"},
        )
    if lock is not None:
        acquired = True
    _persist_model_ref = _canonical_persist_model(engine, payload.model)
    # Known model refs route through accepted Session authority. This prevents a
    # stale browser payload from regaining authority after in-run switch_model.
    # Unknown refs still pass through per-call routing for the normal unavailable fact.
    _route_model = payload.model if (payload.model and _persist_model_ref is None) else None
    _explicit_model_change = bool(payload.model_change or payload.new_session)
    _on_run_acquired = (
        (
            lambda sess: _apply_session_model_override(
                sess, _persist_model_ref, explicit_change=_explicit_model_change
            )
        )
        if _persist_model_ref else None
    )
    try:
        # R8.24-D D-D2（DT-1.3）: Web 非流式端点签发人类通道凭据（ingress token）——
        # guard fail-closed（default enforce）下无凭据 user 写入将被拒绝；本接线使
        # Web 通道合法输入携带白名单凭据放行（叠加式改动，外部并行改动零触碰）。
        from llm_loop.core.trace_leak.ingress_token import issue_ingress

        result = engine._run_with_acquired(
            session_id, payload.message, model=_route_model,
            reasoning_effort=payload.reasoning_effort,
            reasoning_mode=payload.reasoning_mode,
            on_run_acquired=_on_run_acquired,
            expected_workspace_epoch=workspace_epoch,
            ingress=issue_ingress("web"),
            user_metadata={"attachments": attachment_facts} if attachment_facts else None,
        )
    except WorkspaceChangedError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_changed", "detail": str(exc)},
        )
    except SessionBusyError as exc:
        # EVO 后台 run 改造（B5/B7）: 同会话已有后台 run 进行中 → 503（与锁超时同语义）
        return UTF8JSONResponse(
            status_code=503,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:  # 如实反馈不静默降级（对齐 PREFERENCE_1）
        logger.exception("engine.run failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "internal_error",
                "detail": f"[程序异常] 引擎执行失败（{type(exc).__name__}: {exc}）。",
            },
        )
    finally:
        if acquired and lock is not None:
            lock.release()

    # M56：飞书来源会话 → 后台推送用户消息 + 回答到飞书（fail-open 不阻断响应）
    try:
        sess = engine.session.load(session_id)
        channel = getattr(sess, "channel", "") or ""
    except Exception as exc:  # noqa: BLE001 — 推送前置读取失败静默跳过（fail-open）
        logger.debug("飞书推送前置读取失败，跳过推送（fail-open）: %s", exc)
        channel = ""
    if channel.startswith("feishu:"):
        from .feishu_push import push_web_chat_to_feishu

        background_tasks.add_task(push_web_chat_to_feishu, channel, payload.message, result.final_answer)

    return ChatResponse(
        session_id=result.session_id,
        final_answer=result.final_answer,
        verification_note=result.verification_note,
        rounds=result.rounds,
        tool_calls=result.tool_calls,
        truncated=result.truncated,
        history_compacted=getattr(result, "history_compacted", False),
        provider_output_truncated=getattr(result, "provider_output_truncated", False),
        run_incomplete=getattr(result, "run_incomplete", False),
        projection_validator_failed=getattr(result, "projection_validator_failed", False),
        projection_rebuilt=getattr(result, "projection_rebuilt", False),
        projection_cannot_fit=getattr(result, "projection_cannot_fit", False),
        model_used=result.model_used,
        fallback_receipt=_result_fallback_receipt(result),
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        tokens_cache_hit=result.tokens_cache_hit,  # M58: 非流式路径透传（DSH 修复 20260817）
        reasoning_content=result.reasoning_content,  # P1-1: 非流式路径透传思考链
        reasoning_mode=result.reasoning_mode,
        reasoning_capable=result.reasoning_capable,
        reasoning_control=result.reasoning_control,
        reasoning_supported=result.reasoning_supported,
        reasoning_effective=result.reasoning_effective,
        reasoning_tokens=result.reasoning_tokens,
        continuation_notice=_done_continuation_notice(engine, request, result.session_id),
    )


def _sse(event_type: str, data: Any) -> str:
    """SSE 事件序列化（data: {json}，design §2.2.2.3）."""
    return f"data: {json.dumps({'type': event_type, 'data': data}, ensure_ascii=False)}\n\n"


def _safe_queue_terminal(
    cb: Callable[[str, str | None], None], status: str, run_error: str | None
) -> None:
    """队列终态回写 fail-open：失败只记日志，绝不影响主响应流."""
    try:
        cb(status, run_error)
    except Exception:  # noqa: BLE001
        logger.exception("human turn queue terminal 回写失败: status=%s", status)


def _fmt_ts(ts: float | None) -> str:
    """时间戳 → HH:MM:SS（busy 提示用；非法/缺失返回空串）."""
    if not ts:
        return ""
    try:
        import datetime

        return datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except Exception:  # noqa: BLE001 — 格式化失败返回空串
        return ""


def _canonical_persist_model(engine: Any, model: str | None) -> str | None:
    """返回可安全持久化的规范模型引用；未知模型不持久化但仍由本次请求如实处理。"""
    if not model:
        return None
    pool = getattr(engine, "llm_pool", None)
    if pool is None:
        return model
    try:
        snapshot_fn = getattr(pool, "registry_snapshot", None)
        registry: Any = snapshot_fn() if callable(snapshot_fn) else pool.registry
        pid, mid = registry.resolve(model)
        return f"{pid}/{mid}"
    except ValueError:
        return None


def _apply_session_model_override(
    session: Any,
    model_ref: str | None,
    *,
    explicit_change: bool = False,
) -> None:
    """Apply one accepted Web model selection without letting stale UI regain authority.

    ``payload.model`` is sent on every Web request for routing/UI continuity, but only
    explicit human ``model_change`` (or the new-session path) may mutate session
    authority. A stale browser snapshot must not create an override on an old session
    that previously had none.

    model-admin design §5.4/§6.2.6: 显式选择写 ``model_override_source="user"``——
    只有 source=="user" 的覆盖可被新会话继承（继承链一跳即止，旧继承态不复制）。
    """
    if not model_ref:
        return
    if not explicit_change:
        return
    session.model_override = model_ref
    session.model_override_source = "user"


def _inherit_shared_model_override(engine: Any) -> tuple[str | None, str | None]:
    """读旧共享当前会话的 (model_override, source)（M60 + model-admin design §5.4）.

    与飞书 SessionMap.inherit_model_override（M52-fix）/ CLI /new 同语义：新建会话
    沿用用户显式所选模型而非回落装配默认；旧共享会话缺失/损坏时不阻断新建。

    model-admin design §6.2.6：只继承 source=="user" 的 override（真人显式选择）；
    inherit/旧隐式态返回 None——切换默认模型后新会话使用新 live 默认，不再被
    旧继承遮蔽。
    """
    from contextlib import suppress

    old_sid = engine.session.get_shared_current()
    if old_sid is None:
        return None, None
    with suppress(Exception):
        sess = engine.session.load(old_sid)
        if sess.model_override and str(
            getattr(sess, "model_override_source", None) or ""
        ) == "user":
            return sess.model_override, "inherit"
        return None, None
    return None, None


def _new_session_model_override(
    engine: Any, requested_model: str | None
) -> tuple[str | None, str | None]:
    """Resolve the (override, source) authority a new Web session is born with.

    A non-empty model in this human request takes precedence over process-global
    ``shared_current``.  If that explicit value is unknown, return ``None`` rather
    than borrowing an unrelated tab/session's model.  M60 inheritance remains the
    fallback only when this request did not explicitly choose a model — and only
    for user-explicit overrides (model-admin design §5.4/§6.2.6).
    """
    if requested_model:
        return _canonical_persist_model(engine, requested_model), "user"
    return _inherit_shared_model_override(engine)


def _create_web_session(engine: Any, requested_model: str | None) -> str:
    """按本请求的模型授权新建会话（model-admin design §7.5）."""
    born_model, born_source = _new_session_model_override(engine, requested_model)
    return str(
        engine.session.create(
            model_override=born_model,
            model_override_source=born_source if born_model else None,
        )
    )


# V12-B5：接续凭据是服务端签发物，绝不接受任何其它来源（客户端字段、用户 metadata、
# 固定「继续」提示都不构成接续授权）。HTTP/直驱路径一律剥离该保留键；只有
# queue_recovery 的服务端派发路径在完成权威判据后才会写入真实凭据。
_RESERVED_USER_METADATA_KEYS = frozenset({"yield_continuation_claim"})


def _sanitized_user_metadata(user_metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    """剥离保留键后的 user_metadata（全部被剥离则返回 None）。"""

    if not isinstance(user_metadata, dict):
        return None
    cleaned = {
        key: value
        for key, value in user_metadata.items()
        if key not in _RESERVED_USER_METADATA_KEYS
    }
    return cleaned or None


def _stream_background(
    runner: Any,
    session_id: str,
    message: str,
    model: str | None,
    reasoning_effort: str | None = None,
    reasoning_mode: str | None = None,
    *,
    resume: bool = False,
    expected_run_generation: str | None = None,
    before_start: Callable[[Any], None] | None = None,
    expected_workspace_epoch: int | None = None,
    user_metadata: dict[str, Any] | None = None,
    queue_terminal: Callable[[str, str | None], None] | None = None,
    signed_web_canary: Any = None,
    submission_id: str | None = None,
    continuation_notice_fn: Callable[[str], str | None] | None = None,
) -> Any:
    """后台 run 订阅生成器（EVO 后台 run 改造）：提交 → 消费事件 → 分片 yield SSE.

    - resume=True: 不提交新 run，订阅已有 run（刷新/切回会话场景）
    - delta: text/reasoning/tool_round/tool_result 分片独立 yield（机械事实直传）
    - done: 终态九字段（对齐非流式 ChatResponse）
    - error: 引擎异常如实回执
    - finally: unsubscribe（SSE 断连只停订阅，后台线程不受影响、继续落盘）
    """
    try:
        # R8.24-D D-D2（DT-1.3④盘点补齐）: 后台 run 提交同样携带 web 通道凭据
        # （runner 线程体透传 run_stream ingress；resume 不提交新 run 不需要凭据）。
        from llm_loop.core.trace_leak.ingress_token import issue_ingress

        start_kwargs: dict[str, Any] = {
            "model": model,
            "reasoning_effort": reasoning_effort,
            "reasoning_mode": reasoning_mode,
            "resume": resume,
            "before_start": before_start,
            "expected_workspace_epoch": expected_workspace_epoch,
            "ingress": None if resume else issue_ingress("web"),
        }
        if resume:
            start_kwargs["expected_run_generation"] = expected_run_generation
        if not resume:
            start_kwargs.update({key: value for key, value in {
                "user_metadata": _sanitized_user_metadata(user_metadata),
                "terminal_callback": queue_terminal,
                "signed_web_canary": signed_web_canary, "submission_id": submission_id,
            }.items() if value is not None})
        handle, q = runner.start(session_id, message, **start_kwargs)
    except WorkspaceChangedError as exc:
        yield _sse("error", {"error": "workspace_changed", "detail": str(exc)})
        return
    except RunGenerationMismatchError as exc:
        # TOCTOU closure: route preflight may race a terminal/new run transition;
        # runner rechecks under its registry lock and returns a typed mechanical fault.
        yield _sse(
            "error",
            {
                "error": "run_generation_mismatch",
                "detail": "恢复目标已不是原运行代次；拒绝订阅新的 run。",
                "expected_run_generation": exc.expected_run_generation,
                "actual_run_generation": exc.actual_run_generation,
            },
        )
        return
    except WorkspaceAdmissionBusyError as exc:
        # 工作区过渡/准入排队超时：目标会话并没有在生成，不得沿用 session_busy
        # 文案（"该会话正在生成中"）；如实回 workspace_busy 供前端重试。
        yield _sse("error", {"error": "workspace_busy", "detail": str(exc)})
        return
    if handle is not None:
        # First provider-independent receipt.  The browser records this before any model
        # delta so a later reconnect can name the exact execution instead of "latest".
        yield _sse(
            "run_started",
            {
                "session_id": session_id,
                "run_generation": handle.run_generation,
            },
        )
    if q is None:
        if resume:
            # DSH 017 ② 语义区分：resume 场景无进行中 run（已结束/不存在）→
            # no_active_run（前端据此直接重载已生成内容），区别于真正 busy
            yield _sse(
                "error",
                {
                    "error": "no_active_run",
                    "detail": "没有进行中的后台任务（run 已结束或不存在），可直接刷新查看结果",
                    "status": {},
                },
            )
            return
        # 提交被拒（同会话已有 running run）→ 附状态信息，前端可轮询
        snap = runner.get_handle(session_id) or {}
        yield _sse(
            "error",
            {
                "error": "session_busy",
                "detail": "该会话正在生成中"
                + (f"（开始于 {_fmt_ts(snap.get('started_at'))}）" if snap.get("started_at") else "")
                + "，完成后即可继续发送；可稍后刷新查看结果",
                "status": snap,
            },
        )
        return
    try:
        # 审查 P2 修复: 断连解绑提速——q.get 超时 15s→2s。同步生成器无法
        # await is_disconnected，断连靠 ASGI 在 yield 挂起点注入 GeneratorExit；
        # 短超时让循环更快回到 yield 挂起点（断连后订阅残留从 ~15s 降到 ~2s，
        # 期间不再长时间向无人消费的队列 put 事件）。
        pending_event: dict | None = None
        while True:
            if pending_event is not None:
                ev, pending_event = pending_event, None
            else:
                try:
                    ev = q.get(timeout=2.0)
                except queue.Empty:
                    # 防御超时（正常 run 必有终态）；后台长时间无 delta（如工具执行）时
                    # 保持连接等待。断连由 ASGI 在 yield 挂起点注入 GeneratorExit。
                    # Transport liveness only, never model output or a new run.
                    yield ": keepalive\n\n"
                    continue
            etype = ev["type"]
            if etype == "delta":
                retry = getattr(ev["delta"], "provider_retry", None)
                if retry is not None:
                    yield _sse("provider_retry", {
                        "reason": retry.reason,
                        "retry_index": retry.retry_index,
                        "max_retries": retry.max_retries,
                    })
                    continue
                # 2026-09-23 CPU #1：合并窗口内连续 delta 同通道拼接为一帧；
                # 非.delta 事件经 pending 保序穿透（终态/工具事件零延迟）。
                text_parts: list[str] = []
                reason_parts: list[str] = []
                tool_rounds: list[Any] = []
                tool_results: list[Any] = []
                cur = ev["delta"]
                while True:
                    t = getattr(cur, "text", None)
                    if t:
                        text_parts.append(t)
                    r = getattr(cur, "reasoning", None)
                    if r:
                        reason_parts.append(r)
                    tr = getattr(cur, "tool_round", None)
                    if tr is not None:
                        tool_rounds.append(tr)
                    tres = getattr(cur, "tool_result", None)
                    if tres is not None:
                        tool_results.append(tres)
                    deadline = time.monotonic() + _DELTA_COALESCE_S
                    nxt = None
                    while True:
                        remain = deadline - time.monotonic()
                        if remain <= 0:
                            break
                        try:
                            nxt = q.get(timeout=remain)
                            break
                        except queue.Empty:
                            nxt = None
                            break
                    if (
                        nxt is None or nxt["type"] != "delta"
                        or getattr(nxt.get("delta"), "provider_retry", None) is not None
                    ):
                        pending_event = nxt
                        break
                    cur = nxt["delta"]
                if text_parts:
                    yield _sse("answer_delta", {"data": "".join(text_parts)})
                if reason_parts:
                    yield _sse("reasoning_delta", {"data": "".join(reason_parts)})
                for tr in tool_rounds:
                    yield _sse(
                        "tool_round",
                        {
                            "tool_name": getattr(tr, "tool_name", ""),
                            "round_index": getattr(tr, "round_index", 0),
                            "args_summary": getattr(tr, "args_summary", ""),
                            "tool_call_id": getattr(tr, "tool_call_id", ""),
                        },
                    )
                for tool_result in tool_results:
                    yield _sse(
                        "tool_result",
                        {
                            "tool_name": getattr(tool_result, "tool_name", ""),
                            "tool_call_id": getattr(tool_result, "tool_call_id", ""),
                            "status": getattr(tool_result, "status", ""),
                            "duration_ms": getattr(tool_result, "duration_ms", None),
                            "result_chars": getattr(tool_result, "result_chars", None),
                        },
                    )
            elif etype == "done":
                result = ev["result"]
                yield _sse(
                    "done",
                    {
                        "session_id": getattr(result, "session_id", session_id),
                        "final_answer": getattr(result, "final_answer", ""),
                        "verification_note": getattr(result, "verification_note", None),
                        "continuation_notice": (
                            continuation_notice_fn(session_id) if continuation_notice_fn else None
                        ),
                        "rounds": getattr(result, "rounds", 0),
                        "tool_calls": getattr(result, "tool_calls", 0),
                        "truncated": getattr(result, "truncated", False),
                        "history_compacted": getattr(result, "history_compacted", False),
                        "provider_output_truncated": getattr(result, "provider_output_truncated", False),
                        "run_incomplete": getattr(result, "run_incomplete", False),
                        "projection_validator_failed": getattr(result, "projection_validator_failed", False),
                        "projection_rebuilt": getattr(result, "projection_rebuilt", False),
                        "projection_cannot_fit": getattr(result, "projection_cannot_fit", False),
                        "model_used": getattr(result, "model_used", ""),
                        "fallback_receipt": _result_fallback_receipt(result),
                        "tokens_in": getattr(result, "tokens_in", 0),
                        "tokens_out": getattr(result, "tokens_out", 0),
                        "tokens_cache_hit": getattr(result, "tokens_cache_hit", 0),
                        "reasoning_content": getattr(result, "reasoning_content", ""),
                        "reasoning_mode": getattr(result, "reasoning_mode", "auto"),
                        "reasoning_capable": getattr(result, "reasoning_capable", False),
                        "reasoning_control": getattr(result, "reasoning_control", "unknown"),
                        "reasoning_supported": getattr(result, "reasoning_supported", False),
                        "reasoning_effective": getattr(result, "reasoning_effective", False),
                        "reasoning_tokens": getattr(result, "reasoning_tokens", None),
                    },
                )
                return
            elif etype == "error":
                code = ev.get("error_code", "internal_error")
                if code == "session_busy":
                    detail = "会话繁忙，请稍后重试"
                elif code == "queue_ingress_durability_unavailable":
                    detail = "排队消息持久化边界不可用，本次尚未执行；队列项已保留可重试"
                else:
                    detail = f"[程序异常] 引擎执行失败（{ev['error']}）。"
                yield _sse("error", {"error": code, "detail": detail})
                return
    finally:
        runner.unsubscribe(session_id, q)  # 断连/完成：停止订阅，后台线程不受影响


@router.post("/api/v1/chat/stream")
def chat_stream(
    payload: ChatRequest,
    request: Request,
) -> Response:
    """真流式对话端点（SSE）：answer_delta* → done（九字段）| error.

    真流式仅作用于最终回答轮（中间工具轮无可见文本、同步等待）；终态 done 携带完整
    ChatResponse 九字段，与非流式 POST /api/v1/chat 内容等价（spec 5.2 规则 4）。

    EVO 后台 run 改造：装配了 runner 时走"提交 + 订阅"（run 在后台线程执行，SSE 断连
    只停订阅、run 继续落盘）；否则回退旧生成器直驱（RUNNER_BACKGROUND=0 或未装配）。
    """
    engine = _engine_from(request)

    # 会话查/建与workspace切换互斥；响应生成延迟执行时再用epoch复核归属。
    try:
        with engine.workspace_snapshot() as workspace_epoch:
            attachment_scope = _current_attachment_workspace_scope(engine)
            try:
                attachment_facts = _resolve_chat_attachment_facts(
                    engine, payload.attachments, workspace_scope=attachment_scope
                )
            except AttachmentError as exc:
                return UTF8JSONResponse(
                    status_code=400,
                    content={"error": "invalid_attachment", "detail": str(exc)},
                )
            if getattr(payload, "new_session", False):
                # 与同步入口相同：本请求显式模型优先于进程级 shared_current；
                # 未显式选模型时才走 M60 继承（fail-open → None）。
                # 2026-10-13 加固：同传组合本身是前端状态异常（newSessionPending 与
                # 残留 currentSessionId 并存）的信号，打 warn 便于观测定位。
                if payload.session_id is not None:
                    logger.warning(
                        "chat new_session=true combined with session_id=%s "
                        "(frontend session-state anomaly signal; new_session wins)",
                        payload.session_id,
                    )
                session_id = _create_web_session(engine, payload.model)
                engine.session.set_shared_current(session_id)
            elif payload.session_id is not None:
                if not engine.session.exists(payload.session_id):
                    return UTF8JSONResponse(
                        status_code=404,
                        content={
                            "error": "session_not_found",
                            "detail": session_not_found_message(payload.session_id),
                        },
                    )
                if not _web_session_reusable(engine, payload.session_id):
                    return _session_ingress_mismatch_response(payload.session_id)
                session_id = payload.session_id
            else:
                session_id = _resolve_session_id_locked(engine, request, None)
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_busy", "detail": str(exc)},
        )

    _queue_id = getattr(payload, "queue_id", None)
    _queue_store: HumanTurnQueue | None = None
    # _claimed 赋值链路（review P1 澄清）：此处仅初始化占位；下方同函数
    # L1952 经 _queue_store.claimed_item(session_id, _queue_id) 权威核验后
    # 赋值——回执链路完整，不存在"从未赋值"的静默禁用。
    _claimed: dict[str, Any] | None = None
    if _queue_id:
        if bool(getattr(payload, "resume", False)):
            return UTF8JSONResponse(
                status_code=409,
                content={"error": "queue_claim_mismatch", "detail": "排队项不能作为 resume 订阅重放"},
            )
        _queue_store = _human_turn_queue(request)
        _claimed = _queue_store.claimed_item(session_id, _queue_id)
        if _claimed is None or not _queue_claim_matches(payload, _claimed, attachment_facts):
            return UTF8JSONResponse(
                status_code=409,
                content={
                    "error": "queue_claim_mismatch",
                    "detail": "queue_id 不存在、未处于 claimed，或请求事实与领取时冻结值不一致",
                },
            )
        # P1-1：realtime 视觉证据 facts 以**服务端冻结值**进入 run 输入——浏览器
        # relay 不带这些附件（无法重建、不得补传伪造），run 的 user_metadata
        # 仍完整包含 evidence_refs（契约 §2.4：任务输入可见 artifact ref）。
        _frozen_visual_facts = _frozen_realtime_visual_facts(_claimed)
        if _frozen_visual_facts:
            attachment_facts = [*attachment_facts, *_frozen_visual_facts]

    # §8.2-2 消息准入屏障：waiting 窗口内不得发起正式 run。
    # - 有 queue_id：服务端把 claim 回滚为 queued（保 FIFO），回执仍带
    #   queue_id 与操作号；前端按 session_busy 家族语义刷新队列继续等待。
    # - 无 queue_id（直接发送）：服务端 durable 入队后回执带 queue_id。
    _barrier = _service_restart_barrier(request, "web_chat_stream")
    if _barrier is not None:
        _log_barrier_rejection(request, "web_chat_stream", _barrier)
        if _queue_id and _queue_store is not None:
            # 领取项回滚 queued（保持 FIFO 原位）——冻结事实已在队列中，
            # 不再重复入队；回执确认 + 操作号。
            _queue_store.release(session_id, _queue_id)
            return UTF8JSONResponse(
                status_code=503,
                content={
                    "error": "session_busy",
                    "detail": (
                        "服务重启窗口中（操作 "
                        f"{_barrier.operation_id}）：排队项已回滚为 queued，恢复后自动继续。"
                    ),
                    "queue_id": _queue_id,
                    "restart_barrier": _barrier.to_view(),
                },
            )
        # 2026-09-22（切换会话无变化事故）：resume 是订阅协议请求（绑定精确
        # run_generation），不是 human turn——绝不能 durable 入队。此前它走了下方
        # 直接入队分支，把字面量 "resume" 排成毒丸队列项，之后被队列接力当成
        # 真人消息执行。排队重放一个 generation 已过期的订阅毫无意义；拒绝即可：
        # 前端 resume 失败路径自然回退轮询，run 终态仍可见。
        if bool(getattr(payload, "resume", False)):
            return UTF8JSONResponse(
                status_code=503,
                content={
                    "error": "session_busy",
                    "detail": (
                        "服务重启窗口中（操作 "
                        f"{_barrier.operation_id}）：resume 订阅被拒绝（协议请求不入队）；"
                        "前端将回退轮询，run 终态不受影响。"
                    ),
                    "restart_barrier": _barrier.to_view(),
                },
            )
        return _barrier_queued_response(
            request,
            session_id,
            getattr(payload, "message", "") or "",
            _barrier,
            task_kind="web_chat_stream",
            status_code=503,
            extra={"error": "session_busy"},
        )

    # resume identity preflight: never interpret "the current run for this session" as
    # the caller's run.  This closes the ordinary stale-tab case before StreamingResponse
    # is committed; BackgroundRunner repeats the check under its own lock for TOCTOU.
    _resume_requested = bool(getattr(payload, "resume", False))
    _expected_run_generation = getattr(payload, "run_generation", None)
    _resume_runner = getattr(engine, "runner", None)
    if _resume_requested and _resume_runner is not None and _resume_runner.enabled:
        _resume_snap = _resume_runner.get_handle(session_id)
        if _resume_snap is not None:
            _actual_run_generation = str(_resume_snap.get("run_generation") or "")
            if str(_expected_run_generation or "") != _actual_run_generation:
                return UTF8JSONResponse(
                    status_code=409,
                    content={
                        "error": "run_generation_mismatch",
                        "detail": "恢复目标已不是原运行代次；Web 不会订阅同会话的后续 run。",
                        "expected_run_generation": str(_expected_run_generation or ""),
                        "actual_run_generation": _actual_run_generation,
                    },
                )

    # Web 模型选择只在请求成功接单后持久化。未知模型不写 session，
    # 仍交本次 per-call 路由生成“模型不可用”反馈；busy/resume 必须零副作用。
    _persist_model_ref = _canonical_persist_model(engine, payload.model)
    _route_model = payload.model if (payload.model and _persist_model_ref is None) else None
    _explicit_model_change = bool(payload.model_change or payload.new_session)

    # Exact selected Session from operator-owned startup configuration.
    # Invalid canary requests are denied, never silently downgraded to an
    # unbounded/default run. Resume subscribes without creating another Run.
    from llm_loop.resources.task_budget_store import TaskBudgetDeniedError

    try:
        _signed_canary = choose_signed_web_canary(
            request, session_id, model=payload.model,
            resume=_resume_requested, queued=bool(_queue_id),
            attachments=bool(payload.attachments),
        )
    except TaskBudgetDeniedError:
        return UTF8JSONResponse(
            status_code=403,
            content={"error": "budget_canary_not_qualified", "detail": "受控预算会话未通过独立授权条件。"},
        )

    def event_stream():
        # 后台 run 模式（EVO 后台 run 改造，对齐 DSH）：提交 + 订阅；断连只停订阅
        runner = getattr(engine, "runner", None)
        _resume = bool(getattr(payload, "resume", False))
        _before_start = (
            (
                lambda sess: _apply_session_model_override(
                    sess, _persist_model_ref, explicit_change=_explicit_model_change
                )
            )
            if (_persist_model_ref and not _resume)
            else None
        )
        _before_start, _queue_terminal = _queue_run_callbacks(
            request, _queue_store, _claimed, session_id, _queue_id, _before_start
        )

        if not _queue_id and not _resume:
            # V12-P0-529-B3：普通直接发送（无 queue_id）事故入口——在 run 启动前登记
            # 观察项。只登记服务端可信事实（会话 + 事件流 baseline_seq + 工作区/模型），
            # 不存原消息、不伪造 claim、不采信客户端 submission_id。登记失败零副作用，
            # 不影响本次发送（fail-open；恢复入口缺失如实可查）。
            try:
                from llm_loop.web.overload_handoff import observe_direct_turn

                # V12-C65（独审 P1 修复 subagent_3a211767057b）：direct-send 分支
                # 的 `_queue_store` 恒为 None（仅 `if _queue_id:` 分支赋值）——
                # 改用 `_human_turn_queue(request)` 现取，观察项才真正落账
                # （否则 AttributeError 被 except 吞掉，功能静默失效）。
                observe_direct_turn(
                    _human_turn_queue(request),
                    session_id=session_id,
                    event_store=getattr(engine, "_event_store", None),
                    workspace_scope=str(getattr(engine, "workspace_root", "") or ""),
                    workspace_epoch=workspace_epoch,
                    model=_route_model or _persist_model_ref,
                    reasoning_effort=payload.reasoning_effort,
                    reasoning_mode=str(getattr(payload, "reasoning_mode", "") or "auto"),
                )
            except Exception:  # noqa: BLE001 — 观察登记失败不影响本次发送
                logger.debug("direct overload observation failed", exc_info=True)

        if runner is not None and runner.enabled:
            yield from _stream_background(
                runner,
                session_id,
                payload.message,
                _route_model,
                reasoning_effort=payload.reasoning_effort,
                reasoning_mode=payload.reasoning_mode,
                resume=_resume,
                expected_run_generation=_expected_run_generation if _resume else None,
                before_start=_before_start,
                expected_workspace_epoch=workspace_epoch,
                user_metadata={
                    "attachments": attachment_facts,
                    **({"human_turn_queue_id": _queue_id} if _queue_id else {}),
                } if attachment_facts or _queue_id else None,
                queue_terminal=_queue_terminal,
                signed_web_canary=_signed_canary,
                submission_id=payload.submission_id,
                continuation_notice_fn=lambda _sid: _done_continuation_notice(engine, request, _sid),
            )
            return
        if _resume:
            # resume 是“订阅已有后台 run”的协议语义，不是新的 human ingress。
            # runner 关闭/不可用时不能把恢复占位 message 落入旧直驱执行路径。
            yield _sse(
                "error",
                {
                    "error": "no_active_run",
                    "detail": "后台运行器未启用，当前请求不能恢复订阅。",
                },
            )
            return
        # 回退旧路径（生成器直驱，原行为；RUNNER_BACKGROUND=0 或未装配）
        lock = _get_session_lock(request, session_id)
        acquired = False
        if lock is not None and not lock.acquire(timeout=_LOCK_TIMEOUT_S):
            yield _sse("error", {"error": "session_busy", "detail": "会话繁忙，请稍后重试"})
            return
        if lock is not None:
            acquired = True
        try:
            # R8.24-D D-D2（DT-1.3）: Web 流式端点签发人类通道凭据（ingress token），
            # 与非流式端点同源（issue_ingress 幂等，双端点共享 web 通道凭据）。
            from llm_loop.core.trace_leak.ingress_token import issue_ingress

            it = engine._run_stream_with_acquired(
                session_id, payload.message, model=_route_model,
                reasoning_effort=payload.reasoning_effort,
                reasoning_mode=payload.reasoning_mode,
                on_run_acquired=_before_start,
                expected_workspace_epoch=workspace_epoch,
                ingress=issue_ingress("web"),
                user_metadata=_sanitized_user_metadata(
                    {
                        "attachments": attachment_facts,
                        **({"human_turn_queue_id": _queue_id} if _queue_id else {}),
                    }
                    if attachment_facts or _queue_id
                    else None
                ),
            )
            while True:
                try:
                    delta = next(it)
                    retry = getattr(delta, "provider_retry", None)
                    if retry is not None:
                        yield _sse("provider_retry", {
                            "reason": retry.reason,
                            "retry_index": retry.retry_index,
                            "max_retries": retry.max_retries,
                        })
                    # P1-1: text/reasoning 分片独立 yield（并行互不阻塞，spec 4.1.1）
                    # P2-1: tool_round 工具轮次进展独立 yield（三事件并行互不阻塞）
                    if delta.text:
                        yield _sse("answer_delta", {"data": delta.text})
                    if delta.reasoning:
                        yield _sse("reasoning_delta", {"data": delta.reasoning})
                    if delta.tool_round is not None:
                        yield _sse(
                            "tool_round",
                            {
                                "tool_name": delta.tool_round.tool_name,
                                "round_index": delta.tool_round.round_index,
                                "args_summary": delta.tool_round.args_summary,
                                "tool_call_id": delta.tool_round.tool_call_id,
                            },
                        )
                    if delta.tool_result is not None:
                        yield _sse(
                            "tool_result",
                            {
                                "tool_name": delta.tool_result.tool_name,
                                "tool_call_id": delta.tool_result.tool_call_id,
                                "status": delta.tool_result.status,
                                "duration_ms": delta.tool_result.duration_ms,
                                "result_chars": delta.tool_result.result_chars,
                            },
                        )
                except StopIteration as exc:
                    result = exc.value
                    break
        except WorkspaceChangedError as exc:
            if _queue_terminal is not None:
                _safe_queue_terminal(_queue_terminal, "failed", str(exc))
            yield _sse("error", {"error": "workspace_changed", "detail": str(exc)})
            return
        except SessionBusyError as exc:
            if _queue_terminal is not None:
                _safe_queue_terminal(_queue_terminal, "not_started", str(exc))
            yield _sse("error", {"error": "session_busy", "detail": str(exc)})
            return
        except QueuedIngressDurabilityError as exc:
            if _queue_terminal is not None:
                _safe_queue_terminal(_queue_terminal, "not_started", str(exc))
            yield _sse(
                "error",
                {"error": "queue_ingress_durability_unavailable", "detail": str(exc)},
            )
            return
        except Exception as exc:  # noqa: BLE001 — 引擎异常如实反馈（已生成分片不撤回）
            logger.exception("engine.run_stream failed: session_id=%s", session_id)
            if _queue_terminal is not None:
                _safe_queue_terminal(
                    _queue_terminal, "failed", f"[程序异常] {type(exc).__name__}: {exc}"
                )
            yield _sse(
                "error",
                {
                    "error": "internal_error",
                    "detail": f"[程序异常] 引擎执行失败（{type(exc).__name__}: {exc}）。",
                },
            )
            return
        finally:
            if acquired and lock is not None:
                lock.release()

        yield _sse(
            "done",
            {
                "session_id": result.session_id,
                "final_answer": result.final_answer,
                "verification_note": result.verification_note,
                "continuation_notice": _done_continuation_notice(engine, request, result.session_id),
                "rounds": result.rounds,
                "tool_calls": result.tool_calls,
                "truncated": result.truncated,
                "history_compacted": getattr(result, "history_compacted", False),
                "provider_output_truncated": getattr(result, "provider_output_truncated", False),
                "run_incomplete": getattr(result, "run_incomplete", False),
                "projection_validator_failed": getattr(result, "projection_validator_failed", False),
                "projection_rebuilt": getattr(result, "projection_rebuilt", False),
                "projection_cannot_fit": getattr(result, "projection_cannot_fit", False),
                "model_used": result.model_used,
                "fallback_receipt": _result_fallback_receipt(result),
                "tokens_in": result.tokens_in,
                "tokens_out": result.tokens_out,
                "tokens_cache_hit": getattr(result, "tokens_cache_hit", 0),  # M58: 缓存命中
                "reasoning_content": result.reasoning_content,  # P1-1: 终态兜底
                "reasoning_mode": getattr(result, "reasoning_mode", "auto"),
                "reasoning_capable": getattr(result, "reasoning_capable", False),
                "reasoning_control": getattr(result, "reasoning_control", "unknown"),
                "reasoning_supported": getattr(result, "reasoning_supported", False),
                "reasoning_effective": getattr(result, "reasoning_effective", False),
                "reasoning_tokens": getattr(result, "reasoning_tokens", None),
            },
        )
        if _queue_terminal is not None:
            _safe_queue_terminal(_queue_terminal, "completed", None)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/api/v1/chat/stream/status")
def chat_stream_status(session_id: str, request: Request) -> Response:
    """后台 run 状态查询（EVO 后台 run）：running/done/error + 起止时间.

    前端收到 session_busy 或切换/刷新会话时轮询，判断生成是否完成。
    未装配 runner / 无进行中 run → {"running": false}（前端走会话历史兜底）。
    """
    engine = _engine_from(request)
    runner = getattr(engine, "runner", None)
    if runner is None or not runner.enabled:
        return UTF8JSONResponse(content={"running": False, "detail": "后台 run 未启用"})
    snap = runner.get_handle(session_id)
    if snap is None:
        return UTF8JSONResponse(content={"running": False})
    return UTF8JSONResponse(content={"running": True, **snap})


@router.get("/api/v1/chat/stream/submission-status")
def chat_submission_status(submission_id: str, request: Request, session_id: str | None = None) -> Response:
    """Read-only exact correlation, including a newly allocated session; no ingress."""
    if len(submission_id) != 32 or any(c not in "0123456789abcdef" for c in submission_id):
        return UTF8JSONResponse(status_code=400, content={"detail": "invalid submission_id"})
    runner = getattr(_engine_from(request), "runner", None)
    snap = runner.get_submission_handle(submission_id, session_id) if runner is not None and runner.enabled else None
    return UTF8JSONResponse(content={"state": "active", **snap} if snap else {"state": "unknown"},
                            headers={"Cache-Control": "no-store"})


@router.post("/api/v1/chat/cancel")
def chat_cancel(payload: ChatCancelRequest, request: Request) -> Response:
    """停止当前会话的后台 run（2026-08-23 停止按钮修复）.

    前端 stopStreaming 在 abort SSE 订阅后调用本端点——SSE 断连只停订阅、
    后台 run 线程会继续执行（EVO 后台 run 语义），需显式请求取消：
    runner.cancel() 置 handle.cancelled → 引擎主循环每轮检查后提前终止。
    """
    engine = _engine_from(request)
    runner = getattr(engine, "runner", None)
    if runner is None or not runner.enabled:
        return UTF8JSONResponse(
            content={"cancelled": False, "detail": "后台 run 未启用（无取消需求）"}
        )
    # Native/modern clients can bind the *exact* Run generation. The background
    # runner checks this under its own lock, so the comparison and stop are
    # atomic even if a different Run starts between HTTP preflight and dispatch.
    expected = payload.run_generation
    ok = (
        runner.cancel(payload.session_id, expected_run_generation=expected)
        if expected is not None else runner.cancel(payload.session_id)
    )
    if not ok and expected is not None:
        snap = runner.get_handle(payload.session_id)
        actual = str((snap or {}).get("run_generation") or "")
        if actual and actual != expected:
            return UTF8JSONResponse(
                status_code=409,
                content={"error": "run_generation_mismatch",
                         "detail": "拒绝取消不同运行代次", "actual_run_generation": actual},
            )
    return UTF8JSONResponse(content={"cancelled": ok})


@router.get("/api/v1/artifacts/{artifact_id}")
def artifact_hydrate(artifact_id: str, request: Request) -> Response:
    """验证的 workspace artifact 字节水合端点（harmonyos CONTRACT Required verification #4）.

    仅接受 ``artifact://v1/<32hex>`` 的 id 部分；workspace 归属与 SHA256
    readback 由 ``WorkspaceArtifactStore.hydrate`` 保证。不存在/越权统一
    404（防枚举），blob 完整性失败 409。本端点无 blob 写路径。
    """
    engine = _engine_from(request)
    chars = set("0123456789abcdef")
    if len(artifact_id) != 32 or any(c not in chars for c in artifact_id):
        return UTF8JSONResponse(status_code=404, content={"error": "artifact_not_found"})
    store = WorkspaceArtifactStore(
        getattr(getattr(engine, "settings", None), "data_dir", "./data")
    )
    try:
        resolution, data = store.hydrate(
            "artifact://v1/" + artifact_id,
            workspace_scope=_current_attachment_workspace_scope(engine),
        )
    except ArtifactError as exc:
        if "完整性" in str(exc):
            return UTF8JSONResponse(
                status_code=409, content={"error": "artifact_integrity_failure"}
            )
        return UTF8JSONResponse(status_code=404, content={"error": "artifact_not_found"})
    record = resolution.record
    headers = {
        "X-Artifact-Ref": record.ref,
        "X-Artifact-Sha256": record.sha256,
        "X-Artifact-Size-Bytes": str(record.size_bytes),
        "X-Artifact-Relative-Path": record.relative_path,
        "X-Artifact-Workspace-Path-State": resolution.workspace_path_state,
    }
    if resolution.current_sha256 is not None:
        headers["X-Artifact-Workspace-Path-Sha256"] = resolution.current_sha256
    return Response(content=data, media_type="application/octet-stream", headers=headers)


class AutonomyControlRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    mandate_id: str = Field(min_length=1, max_length=128)
    revision: int = Field(gt=0, strict=True)
    action: str = Field(pattern="^(pause|resume|revoke)$")


class DeliveryAuthorizationControlRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    action: str = Field(pattern="^(approve|deny|revoke)$")
    reason: str = Field(default="", max_length=500)
    capabilities_sha256: str = Field(default="", max_length=128)


@router.get("/api/v1/chat/autonomy")
def chat_autonomy(request: Request, session_id: str = Query(...)) -> Response:
    from llm_loop.web.autonomy_runtime import projection

    engine = _engine_from(request)
    if not _web_session_reusable(engine, session_id):
        return _session_ingress_mismatch_response(session_id)
    try:
        row = projection(engine, _human_turn_queue(request), session_id)
        return UTF8JSONResponse(content={"autonomy": row}, headers={"Cache-Control": "no-store"})
    except Exception:  # noqa: BLE001 — unavailable must not be displayed as stopped
        logger.warning("autonomy projection unavailable", exc_info=True)
        return UTF8JSONResponse(status_code=503, content={"error": "autonomy_unavailable"})


@router.post("/api/v1/chat/autonomy")
def control_autonomy(request: Request, payload: AutonomyControlRequest) -> Response:
    from llm_loop.core.autonomy_mandate import AutonomyMandateStore
    from llm_loop.introspection.goal import GoalStore

    engine = _engine_from(request)
    sid = payload.session_id
    if not _web_session_reusable(engine, sid):
        return _session_ingress_mismatch_response(sid)
    try:
        audit = engine.corrections.audit_dir
        store = AutonomyMandateStore(audit)
        row = store.latest(sid)
        if (not row or row["mandate_id"] != payload.mandate_id
                or GoalStore(audit).active_identity(sid) != (row["goal_id"], row["goal_generation"])):
            raise ValueError("stale mandate")
        store.control(payload.mandate_id, sid, payload.revision, payload.action)
        if payload.action == "revoke":
            from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

            DeliveryAuthorizationStore(audit).revoke_for_mandate(
                payload.mandate_id, reason="mandate_revoked"
            )
    except (KeyError, ValueError):
        return UTF8JSONResponse(status_code=409, content={"error": "autonomy_changed"})
    except Exception:  # noqa: BLE001 — re-read authoritative state before any retry
        logger.warning("autonomy control unavailable", exc_info=True)
        return UTF8JSONResponse(status_code=503, content={"error": "autonomy_unavailable"})
    return UTF8JSONResponse(content={"ok": True})


@router.get("/api/v1/chat/delivery-authorization")
def get_delivery_authorization(
    request: Request, session_id: str = Query(...)
) -> Response:
    """只读查看本会话交付授权包（active/requested/expired/...）。"""
    from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore

    engine = _engine_from(request)
    if not _web_session_reusable(engine, session_id):
        return _session_ingress_mismatch_response(session_id)
    try:
        store = DeliveryAuthorizationStore(engine.corrections.audit_dir)
        records = store.list_for_session(session_id)
        items = []
        for rec in records:
            row = store.summary(rec)
            row["reason"] = rec.get("reason", "")
            items.append(row)
        return UTF8JSONResponse(content={"envelopes": items}, headers={"Cache-Control": "no-store"})
    except Exception:  # noqa: BLE001 — 不可读不得伪装为空
        logger.warning("delivery authorization projection unavailable", exc_info=True)
        return UTF8JSONResponse(status_code=503, content={"error": "delivery_authorization_unavailable"})


@router.post("/api/v1/chat/delivery-authorization")
def control_delivery_authorization(
    request: Request, payload: DeliveryAuthorizationControlRequest
) -> Response:
    """宿主人工审批通道（Web）：approve/deny/revoke 一次授权包申请。"""
    from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
    from llm_loop.introspection.goal import GoalStore

    engine = _engine_from(request)
    sid = payload.session_id
    if not _web_session_reusable(engine, sid):
        return _session_ingress_mismatch_response(sid)
    try:
        audit = engine.corrections.audit_dir
        store = DeliveryAuthorizationStore(audit)
        row = next(
            (r for r in store.list_for_session(sid) if r.get("envelope_id") == payload.request_id),
            None,
        )
        if row is None:
            raise KeyError("unknown delivery authorization request")
        if payload.action == "approve":
            ident = GoalStore(audit).active_identity(sid)
            if ident != (row.get("goal_id"), row.get("goal_generation")):
                raise ValueError("stale goal binding")
            out = store.approve(
                payload.request_id, channel="web", approved_by="web_session",
                canonical_sha256=payload.capabilities_sha256,
            )
        elif payload.action == "deny":
            out = store.deny(
                payload.request_id,
                reason=payload.reason,
                channel="web",
                approved_by="web_session",
            )
        else:
            out = store.revoke(
                payload.request_id, reason=payload.reason or "user_revoked", actor="web"
            )
        return UTF8JSONResponse(
            content={
                "ok": True,
                "envelope_id": out.get("envelope_id", ""),
                "status": DeliveryAuthorizationStore.effective_state(out),
            }
        )
    except (KeyError, ValueError):
        return UTF8JSONResponse(status_code=409, content={"error": "delivery_authorization_changed"})
    except Exception:  # noqa: BLE001 — 不可读不得伪装成功
        logger.warning("delivery authorization control unavailable", exc_info=True)
        return UTF8JSONResponse(status_code=503, content={"error": "delivery_authorization_unavailable"})


@router.get("/api/v1/chat/queue")
def queue_list(request: Request, session_id: str = Query(..., description="会话 ID")) -> Response:
    """查看会话的活跃排队项（FIFO 序；触发 claimed 悬挂 reaper）.

    另含过载耗尽交接项的只读投影（V12-529-B4 / D2 契约）：复用本受鉴权端点，
    不新建调度层；投影失败如实标注 ``overload_handoffs_available=false``，不以空
    列表冒充「无交接项」。
    """
    hq = _human_turn_queue(request)
    items = hq.list_active(session_id)
    handoffs: list[dict] = []
    handoffs_available = True
    try:
        from llm_loop.web.overload_handoff import overload_handoff_view

        handoffs = overload_handoff_view(hq, session_id=session_id)
    except Exception:  # noqa: BLE001 — 只读投影失败不得影响队列列表，但必须如实标注
        logger.warning("overload handoff 投影不可用", exc_info=True)
        handoffs = []
        handoffs_available = False
    continuations: list[dict] = []
    continuations_available = True
    try:
        from llm_loop.web.yield_continuation import continuation_view

        engine = _engine_from(request)
        session_store = getattr(engine, "session", None)
        continuations = continuation_view(
            hq,
            session_id=session_id,
            event_store=getattr(engine, "_event_store", None),
            session_exists_probe=(
                getattr(session_store, "exists", None) if session_store is not None else None
            ),
        )
    except Exception:  # noqa: BLE001 — 只读投影失败不得影响队列列表，但必须如实标注
        logger.warning("continuation 投影不可用", exc_info=True)
        continuations = []
        continuations_available = False
    expired_observations: list[dict] = []
    observations_available = True
    try:
        from llm_loop.web.human_turn_queue import OVERLOAD_DIRECT_ORIGIN
        from llm_loop.web.overload_handoff import HOLD_RECOVERY_CONDITIONS

        for it in hq.snapshot_items():
            if it.get("origin") != OVERLOAD_DIRECT_ORIGIN:
                continue
            if str(it.get("session_id") or "") != str(session_id):
                continue
            if str(it.get("status") or "") != "expired":
                continue
            reason_code = str(it.get("expire_reason") or "")
            expired_observations.append(
                {
                    "queue_id": str(it.get("queue_id") or ""),
                    "session_id": str(it.get("session_id") or ""),
                    "state": "expired",
                    "reason_code": reason_code,
                    "recovery_condition": HOLD_RECOVERY_CONDITIONS.get(reason_code, ""),
                    "baseline_seq": it.get("baseline_seq"),
                    "recorded_at": float(it.get("created_at") or 0),
                    "terminal_at": float(it.get("terminal_at") or 0),
                    "model": it.get("model"),
                }
            )
    except Exception:  # noqa: BLE001 — 同上：如实标注不可用
        logger.warning("过期观察项投影不可用", exc_info=True)
        expired_observations = []
        observations_available = False
    return UTF8JSONResponse(
        content={
            "items": items,
            "count": len(items),
            "queued": sum(1 for it in items if it.get("status") == "queued"),
            "claimed": sum(1 for it in items if it.get("status") == "claimed"),
            "overload_handoffs": handoffs,
            "overload_handoffs_count": len(handoffs),
            "overload_handoffs_available": handoffs_available,
            # V12-B5：安全让出/已结算截断的统一接续项（只读投影，含 reason_code、
            # 恢复条件、下次恢复时间与实际结果）。
            "continuations": continuations,
            "continuations_count": len(continuations),
            "continuations_available": continuations_available,
            # 过期观察项（不产生交接项）及其过期原因——此前未进投影。
            "expired_observations": expired_observations,
            "expired_observations_count": len(expired_observations),
            "expired_observations_available": observations_available,
        }
    )


@router.post("/api/v1/chat/queue", status_code=202)
def queue_enqueue(payload: QueueEnqueueRequest, request: Request) -> Response:
    """入队：生成中 Cmd/Ctrl+Enter 插话；冻结本条事实（message/attachments/model）.

    会话不存在 → 404；附件引用非法 → 400（与 /chat 同规则）。
    """
    engine = _engine_from(request)
    if not engine.session.exists(payload.session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={
                "error": "session_not_found",
                "detail": session_not_found_message(payload.session_id),
            },
        )
    if not _web_session_reusable(engine, payload.session_id):
        return _session_ingress_mismatch_response(payload.session_id)
    try:
        with engine.workspace_snapshot():
            attachment_facts = _resolve_chat_attachment_facts(
                engine,
                payload.attachments,
                workspace_scope=_current_attachment_workspace_scope(engine),
            )
    except (AttachmentError, WorkspaceBusyError) as exc:
        return UTF8JSONResponse(
            status_code=400 if isinstance(exc, AttachmentError) else 409,
            content={"error": "invalid_attachment" if isinstance(exc, AttachmentError) else "workspace_busy", "detail": str(exc)},
        )
    hq = _human_turn_queue(request)
    try:
        item = hq.enqueue(
            payload.session_id,
            payload.message,
            attachments=[ref.model_dump() if hasattr(ref, "model_dump") else dict(ref) for ref in payload.attachments],
            model=payload.model,
            model_change=payload.model_change,
            reasoning_effort=payload.reasoning_effort,
            reasoning_mode=payload.reasoning_mode,
            attachment_facts=attachment_facts,
        )
    except QueuePersistError as exc:
        # Phase3 D2 二分：持久化失败分级透出（不静默吞、不假装成功；503 如实标注）
        return UTF8JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "error": f"queue_persist_{exc.stage}",
                "detail": f"排队持久化失败（{exc.stage}）：{exc}"[:200],
            },
        )
    active = hq.list_active(payload.session_id)
    position = sum(1 for it in active if it.get("status") == "queued")
    # M1 事件唤醒：入队即请兜底线程直达该目标（会话忙时安全留队，busy 由
    # _dispatch_session_now 检查；浏览器正常领取不受影响——同一原子路径单赢家）
    _poke_queue_fallback(request, payload.session_id)
    return UTF8JSONResponse(
        status_code=202,
        content={"queue_id": item["queue_id"], "position": position, "item": item},
    )


@router.delete("/api/v1/chat/queue")
def queue_cancel(payload: QueueCancelRequest, request: Request) -> Response:
    """取消排队项（仅 queued 可取消；claimed 已进入发送流程不可取消）."""
    hq = _human_turn_queue(request)
    item = hq.cancel_with_item(payload.session_id, payload.queue_id, cancelled_by="user")
    if item is None:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "queue_cancel_conflict",
                "detail": "排队项不存在或已在发送中，无法取消",
            },
        )
    return UTF8JSONResponse(content={"ok": True, "item": item})


@router.post("/api/v1/chat/queue/continuation/recheck", status_code=202)
def continuation_recheck(payload: ContinuationRecheckRequest, request: Request) -> Response:
    """接续项「重新申请」的最小幂等入口（V12-B6 / D2 help 67683739ff30）。

    语义（不新建调度层、不绕过授权、不产生未知副作用）：
    - 只把**终态 HOLD** 的接续项交回既有 bounded tick，按**同一权威事实**重判；
    - 不新建第二条接续项、不签发凭据、不结算、不重放原消息、不启动 run；
    - 幂等键 = ``handoff_id``：同一 handoff 重复请求只改同一行（already_requested），
      绝不重复结算；
    - 响应回原 ``queue_id`` 与**权威状态**；202 = 已受理（真正执行在 bounded tick），
      409 = 状态冲突/不可申请，404 = 不存在，503 = 账本未知/持久化不确定。
      403 保留给路由级鉴权（require_api_key），本处理器不自行放行任何权限。
    """

    hq = _human_turn_queue(request)
    from llm_loop.web.human_turn_queue import YIELD_CONTINUATION_ORIGIN

    try:
        items = hq.continuation_items()
    except Exception:  # noqa: BLE001 — 账本不可读即未知（不得以 200/202 冒充受理）
        logger.warning("continuation recheck 账本不可读", exc_info=True)
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "continuation_recheck_unavailable",
                "detail": "账本暂不可读；未受理、未改变任何状态",
            },
        )
    target = next(
        (
            it
            for it in items
            if str(it.get("queue_id") or "") == payload.queue_id
            and str(it.get("session_id") or "") == payload.session_id
            and it.get("origin") == YIELD_CONTINUATION_ORIGIN
        ),
        None,
    )
    if target is None:
        return UTF8JSONResponse(
            status_code=404,
            content={
                "error": "continuation_not_found",
                "detail": "该会话下没有此接续项",
            },
        )
    receipt = hq.request_continuation_recheck(
        payload.queue_id,
        expected_handoff_id=payload.handoff_id,
        now=time.time(),
    )
    if not receipt.get("applied"):
        reason = str(receipt.get("reason_code") or "")
        if reason in {"yield_continuation_persist_uncertain", "yield_continuation_not_committed"}:
            status_code = 503
            error = "continuation_recheck_unavailable"
            detail = "账本持久化状态不确定；未受理、未改变任何状态，请稍后重试"
        elif reason == "yield_continuation_facts_changed":
            # V13 阶段2（lane-d3b05e2e）：按 reason_code 给中文可操作指引，
            # 不再一律套用“仅终态 HOLD”文案（事实变化≠状态不合规）。
            status_code = 409
            error = "continuation_recheck_conflict"
            detail = ("条目权威事实已变化（handoff 标识不匹配）：请刷新接续列表后"
                      "使用最新条目重试；若持续出现，说明该条目已被更新的接续事实"
                      "取代，请勿重复操作")
        else:
            status_code = 409
            error = "continuation_recheck_conflict"
            detail = "接续项当前状态不可重新申请（仅终态 HOLD 可重判）"
        return UTF8JSONResponse(
            status_code=status_code,
            content={
                "error": error,
                "reason_code": reason,
                "queue_id": payload.queue_id,
                "state": str(receipt.get("status") or target.get("status") or ""),
                "detail": detail,
            },
        )
    item = receipt.get("item") or {}
    return UTF8JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "accepted": True,
            "queue_id": payload.queue_id,
            "handoff_id": payload.handoff_id,
            "already_requested": bool(receipt.get("already_requested")),
            # 权威状态：实际重判与派发仍由 bounded tick + 凭据签发 + D 侧 attach 决定。
            "state": str(item.get("status") or ""),
            "hold_reason": str(item.get("hold_reason") or ""),
            "recheck_at": float(item.get("recheck_at") or 0),
            "item": item,
        },
    )


@router.post("/api/v1/chat/queue/continuation/settle", status_code=202)
def continuation_settle(payload: ContinuationSettleRequest, request: Request) -> Response:
    """接续项「已承接结清」的最小幂等入口（V13-D2，Owner 2026-12-11 授权链）.

    语义（不新建调度层、不绕过授权、不产生未知副作用）：
    - 仅把**终态 HOLD 且无未结算面**的接续项记为由新 run 承接（``absorbed`` 终态）；
      机械前置在账本层 ``settle_continuation_absorbed`` fail-closed 核验（终态 HOLD、
      handoff_id/facts_sha 精确匹配、无未结算面、承接代次 ≠ 原代次、goal 绑定一致）；
    - 不签发凭据、不启动 run、不重放、不重算预算、不删除任何事实（审计保留）；
    - 幂等键 = ``handoff_id``：同一 handoff 重复请求只触达同一行
      （already_absorbed=True），绝不重复结算；
    - 响应回原 ``queue_id`` 与**权威状态**；202 = 已结清（账本层原子 CAS 后即终态），
      409 = 状态冲突/机械前置不满足（零写入），404 = 不存在，
      503 = 账本未知/持久化不确定。403 保留给路由级鉴权（require_api_key）。
    """

    hq = _human_turn_queue(request)
    from llm_loop.web.human_turn_queue import (
        YIELD_CONTINUATION_ORIGIN,
        handoff_facts_sha256,
    )

    try:
        items = hq.continuation_items()
    except Exception:  # noqa: BLE001 — 账本不可读即未知（不得以 200/202 冒充结清）
        logger.warning("continuation settle 账本不可读", exc_info=True)
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "continuation_settle_unavailable",
                "detail": "账本暂不可读；未受理、未改变任何状态",
            },
        )
    target = next(
        (
            it
            for it in items
            if str(it.get("queue_id") or "") == payload.queue_id
            and str(it.get("session_id") or "") == payload.session_id
            and it.get("origin") == YIELD_CONTINUATION_ORIGIN
        ),
        None,
    )
    if target is None:
        return UTF8JSONResponse(
            status_code=404,
            content={
                "error": "continuation_not_found",
                "detail": "该会话下没有此接续项",
            },
        )
    _handoff_raw = target.get("handoff")
    facts = _handoff_raw if isinstance(_handoff_raw, dict) else {}
    receipt = hq.settle_continuation_absorbed(
        payload.queue_id,
        expected_handoff_id=payload.handoff_id,
        expected_facts_sha256=handoff_facts_sha256(facts),
        absorbed_by_run_generation=payload.absorbed_by_run_generation,
        absorbed_goal_id=payload.absorbed_goal_id,
        absorbed_evidence=payload.absorbed_evidence,
        now=time.time(),
    )
    if not receipt.get("applied"):
        reason = str(receipt.get("reason_code") or "")
        if reason in {"yield_continuation_persist_uncertain", "yield_continuation_not_committed"}:
            status_code = 503
            error = "continuation_settle_unavailable"
        elif reason == "yield_continuation_missing":
            return UTF8JSONResponse(
                status_code=404,
                content={"error": "continuation_not_found", "detail": "接续项不存在"},
            )
        else:
            status_code = 409
            error = "continuation_settle_conflict"
        # V13 阶段2（lane-d3b05e2e）：账本层英文机械文案映射为中文可操作指引
        # （人工处置面板直读 detail；reason_code 保留供程序化消费）。
        _settle_raw = str(receipt.get("detail") or "")
        _settle_hints = {
            "absorbed_by_run_generation missing": "缺少承接 run 代次：请填写承接未完成工作的新 run 的 generation 后重试",
            "absorbed_goal_id missing": "缺少承接 goal ID：请填写承接 run 绑定的 goal 后重试",
            "already_absorbed_by_other_generation": "该条目已被另一承接代次结清：请刷新列表查看最新状态，勿重复操作",
            "not_final_hold": "仅终态 HOLD 可结清：请刷新列表确认条目当前状态",
            "unfinished/obligations/settlement not clean": "存在未结算面：请先完成该 run 的义务/结算收口后再结清此接续项",
            "absorbed_by_run_generation == origin_run_generation": "承接代次必须与原 run 代次不同：请填写新 run 的 generation",
            "facts.goal_id unknown; goal binding unverifiable": "条目未绑定可核验的 goal：无法确认承接归属，请人工核验后再操作",
            "absorbed_goal_id != facts.goal_id": "承接 goal 与条目绑定 goal 不一致：请核对后填写正确的 goal ID",
        }
        return UTF8JSONResponse(
            status_code=status_code,
            content={
                "error": error,
                "reason_code": reason,
                "queue_id": payload.queue_id,
                "state": str(receipt.get("status") or target.get("status") or ""),
                "detail": _settle_hints.get(
                    _settle_raw,
                    "机械前置不满足（终态 HOLD/handoff 标识/无未结算面/承接代次≠原代次/goal 绑定任一不符），零写入；请刷新列表核对后重试",
                )[:300],
            },
        )
    item = receipt.get("item") or {}
    return UTF8JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "absorbed": True,
            "queue_id": payload.queue_id,
            "handoff_id": payload.handoff_id,
            "already_absorbed": bool(receipt.get("already_absorbed")),
            "state": str(item.get("status") or ""),
            "absorbed_by_run_generation": str(item.get("absorbed_by_run_generation") or ""),
            "absorbed_at": float(item.get("absorbed_at") or 0),
            "item": item,
        },
    )


@router.post("/api/v1/chat/queue/notification/settle", status_code=202)
def notification_settle(payload: NotificationSettleRequest, request: Request) -> Response:
    """系统通知「已生效」的最小幂等入口（Owner 2026-12-12 03:08 P0，TASK-e45cd68b-008）.

    语义（不新建调度层、不绕过授权、不产生未知副作用）：
    - 仅对 origin=escalation_resume 且 status=queued 的通知，按真实执行回执机械对账
      （服务端权威源：escalation.verify_receipt_served_fact——request approved、
      verify_receipts scope=merge PASS 且身份精确匹配、lane head 可达 main）后落
      served 终态（账本层 ``settle_escalation_resume_served`` CAS，fail-closed）；
    - 不签发凭据、不启动 run、不重放、不消费一次性令牌、不删除任何事实（审计保留，
      未执行审批一律不动）；
    - 幂等键 = queue_id + origin_operation_id；同一通知重复请求只触达同一行
      （already_served=True），绝不重复结算；
    - 响应回原 ``queue_id`` 与权威状态；202 = 已生效（账本层原子 CAS 后即终态），
      409 = 状态冲突/机械前置不满足（零写入，reason_code 透出给 UI 显示禁用原因），
      404 = 不存在，503 = 账本/git 暂不可读（未受理、未改变任何状态）。
      403 保留给路由级鉴权（require_api_key）。
    """

    engine = _engine_from(request)
    hq = _human_turn_queue(request)
    repo_root = str(getattr(engine, "workspace_root", "") or "")
    from llm_loop.tools.escalation import verify_receipt_served_fact
    from llm_loop.web.human_turn_queue import ESCALATION_RESUME_ORIGIN

    try:
        items = hq.snapshot_items()
    except Exception:  # noqa: BLE001 — 账本不可读即未知（不得以 200/202 冒充生效）
        logger.warning("notification settle 账本不可读", exc_info=True)
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "notification_settle_unavailable",
                "detail": "队列账本暂不可读；未受理、未改变任何状态",
            },
        )
    target = next(
        (
            it
            for it in items
            if str(it.get("queue_id") or "") == payload.queue_id
            and str(it.get("session_id") or "") == payload.session_id
            and it.get("origin") == ESCALATION_RESUME_ORIGIN
        ),
        None,
    )
    if target is None:
        return UTF8JSONResponse(
            status_code=404,
            content={
                "error": "notification_not_found",
                "detail": "该会话下没有此系统通知（或其来源类型不支持该入口）",
            },
        )
    rid = str(target.get("origin_operation_id") or "")
    if not rid:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "notification_settle_conflict",
                "reason_code": "escalation_resume_served_identity_changed",
                "queue_id": payload.queue_id,
                "detail": "该通知未携带可核验的请求 ID，不得凭空生效",
            },
        )
    settings = getattr(engine, "settings", None)
    audit_dir = str(
        Path(str(getattr(settings, "data_dir", "./data") or "./data")) / "audit"
    )
    fact = verify_receipt_served_fact(rid, audit_dir=audit_dir, repo_root=repo_root)
    if fact.get("verdict") == "unreadable":
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "notification_settle_unavailable",
                "reason_code": str(fact.get("reason") or ""),
                "queue_id": payload.queue_id,
                "detail": "审批/回执账本或 git 暂不可读；未受理、未改变任何状态",
            },
        )
    if fact.get("verdict") != "served":
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "notification_settle_conflict",
                "reason_code": str(fact.get("reason") or "receipt_not_proven"),
                "queue_id": payload.queue_id,
                "detail": "机械前置不满足（未批准/回执不匹配/尚未合并入 main）；零写入",
            },
        )
    receipt = hq.settle_escalation_resume_served(
        payload.queue_id,
        expected_request_id=rid,
        receipt_id=str(fact.get("receipt_id") or ""),
        served_evidence=str(fact.get("evidence") or ""),
        served_by="user",
        now=time.time(),
    )
    if not receipt.get("applied"):
        reason = str(receipt.get("reason_code") or "")
        if reason in (
            "escalation_resume_served_persist_uncertain",
            "escalation_resume_served_not_committed",
        ):
            status_code = 503
            error = "notification_settle_unavailable"
        elif reason == "escalation_resume_served_missing":
            return UTF8JSONResponse(
                status_code=404,
                content={"error": "notification_not_found", "detail": "系统通知不存在"},
            )
        else:
            status_code = 409
            error = "notification_settle_conflict"
        return UTF8JSONResponse(
            status_code=status_code,
            content={
                "error": error,
                "reason_code": reason,
                "queue_id": payload.queue_id,
                "state": str((receipt.get("item") or {}).get("status") or target.get("status") or ""),
                "detail": str(receipt.get("detail") or "")[:300],
            },
        )
    item = receipt.get("item") or {}
    return UTF8JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "served": True,
            "queue_id": payload.queue_id,
            "request_id": rid,
            "already_served": bool(receipt.get("already_served")),
            "state": str(item.get("status") or ""),
            "served_at": float(item.get("served_at") or 0),
            "served_receipt_id": str(item.get("served_receipt_id") or ""),
            "item": item,
        },
    )


def _live_queue_payload(
    hq: HumanTurnQueue, payload: QueueInterjectRequest, item: dict,
) -> dict:
    from llm_loop.core.trace_leak.ingress_token import delegate_ingress, issue_ingress

    if item.get("origin") == ESCALATION_RESUME_ORIGIN:
        # Never forward the queued body, attachments or a human ingress credential.
        return {
            "queue_id": payload.queue_id,
            "_delegated_ingress": delegate_ingress(issue_ingress("web"), entry="escalation_resume"),
            "_approval_notice": lambda: hq.pending_approval_id(
                payload.session_id, payload.queue_id, payload.run_generation
            ),
            "_on_received": lambda **ctx: hq.mark_interject_received(
                payload.session_id, payload.queue_id, expected_generation=payload.run_generation, **ctx
            ),
        }

    return {
        "queue_id": payload.queue_id,
        "message": item.get("message", ""),
        "attachment_facts": list(item.get("attachment_facts") or []),
        "_ingress": issue_ingress("web"),
        "_on_received": lambda **ctx: hq.mark_interject_received(
            payload.session_id, payload.queue_id, **ctx
        ),
        # Phase3 G1 分级回执（全部 fail-open，回执失败不阻断主链路）：
        # denied=ingress 守卫拒绝；applied=含插话决策产生首个动作或改变终答；
        # cbf=终答结算边界拦截续跑。正文不出现在任何回执/日志（D6）。
        "_on_denied": lambda reason: hq.mark_interject_denied(
            payload.session_id, payload.queue_id, reason
        ),
        "_on_applied": lambda detail: hq.record_interject_applied(
            payload.session_id, payload.queue_id, detail
        ),
        "_on_cbf": lambda detail: hq.record_interject_cbf(
            payload.session_id, payload.queue_id, detail
        ),
    }


@router.post("/api/v1/chat/queue/interject", status_code=202)
def queue_interject(payload: QueueInterjectRequest, request: Request) -> Response:
    """Deliver a queued human turn or verified approval to the exact live Web run.

    "立即" means the next safe model-decision boundary.  This endpoint never mutates
    Session history from the Web thread and never cancels an in-flight tool/provider
    operation merely to make the handoff look immediate.
    """
    engine = _engine_from(request)
    runner = getattr(engine, "runner", None)
    if runner is None or not getattr(runner, "enabled", False):
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "interject_no_live_run",
                "detail": "当前会话没有可接收插话的运行任务；消息仍保留在排队中",
            },
        )
    handle = runner.get_handle(payload.session_id)
    if not handle:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "interject_no_live_run",
                "detail": "当前会话没有可接收插话的运行任务；消息仍保留在排队中",
            },
        )

    actual_run_generation = str(handle.get("run_generation") or "")
    if payload.run_generation != actual_run_generation:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "interject_run_changed",
                "detail": "当前任务已变化；消息仍保留在普通排队中",
            },
        )

    hq = _human_turn_queue(request)
    # run_generation 记入认领事实，供 QueueServerFallback 巡检判孤儿回收
    try:
        item = hq.claim_interject(
            payload.session_id, payload.queue_id, run_generation=actual_run_generation,
            allow_approval=True,
        )
    except ApprovalInterjectError as exc:
        detail = {
            "escalation_resume_already_served": "该审批已有生效回执，不再插入",
            "escalation_resume_scope_changed": "审批所属工作区或会话已变化，未插入",
            "escalation_resume_owner_changed": "审批所属任务已变化，未插入",
        }.get(exc.reason, "审批已失效或无法核验原授权，未插入")
        return UTF8JSONResponse(
            status_code=503 if exc.unavailable else 409,
            content={"ok": False, "error": exc.reason,
                     "detail": "审批账本暂不可用，通知仍保留在队列" if exc.unavailable else detail},
        )
    except QueuePersistError as exc:
        # Phase3 D2：认领未落盘 ⇒ 队列项必然仍为 queued（definitely_not_committed）
        # 或无法裁决（commit_outcome_uncertain）——一律 503 如实透出，不降级重试。
        return UTF8JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "error": f"queue_persist_{exc.stage}",
                "detail": f"插话认领持久化失败（{exc.stage}）：{exc}"[:200],
            },
        )
    if item is None:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "interject_claim_conflict",
                "detail": "该排队项已被领取、取消或不存在，无法立即插入",
            },
        )

    accepted = runner.enqueue_interjection(
        payload.session_id,
        _live_queue_payload(hq, payload, item),
        expected_run_generation=payload.run_generation,
    )
    if not accepted:
        try:
            hq.release_interject(
                payload.session_id, payload.queue_id, expected_generation=actual_run_generation
            )
        except QueuePersistError as exc:
            return UTF8JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "error": f"queue_persist_{exc.stage}",
                    "detail": f"回滚排队持久化失败（{exc.stage}）：{exc}"[:200],
                },
            )
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "interject_run_changed",
                "detail": "当前任务刚刚结束或停止；消息已恢复为普通排队",
            },
        )
    return UTF8JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "queue_id": payload.queue_id,
            "state": "interject_pending",
            "grade": "accepted",
            "grade_reason": "受理≠生效：已进入 live run 信箱；生效分级见 GET /api/v1/chat/queue/item",
        },
    )


@router.get("/api/v1/chat/queue/item")
def queue_item_grade(session_id: str, queue_id: str, request: Request) -> Response:
    """Phase3 G1 只读端点：单个排队项的分级回执（含终态项；零写副作用）.

    grade 全集：queued/requeued/accepted(受理≠生效)/received/applied/
    continued_before_final/denied(含 deny_reason)/cancelled。机械派生，
    不做语义判断；消息必达语义不变（M0 报告 S02/S03/S11/S12 回归保障）。
    """
    hq = _human_turn_queue(request)
    for it in hq.snapshot_items():
        if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
            return UTF8JSONResponse(status_code=200, content={"ok": True, "item": it})
    return UTF8JSONResponse(
        status_code=404,
        content={"ok": False, "error": "queue_item_not_found"},
    )


@router.get("/api/v1/chat/queue/metrics")
def queue_interject_metrics(session_id: str, request: Request) -> Response:
    """Phase3 G2 只读端点：插话三口径时延聚合（t_ack/t_persist/t_effect/t_applied）.

    - P50/P95 为最近邻序法（机械可复算）；n=0 → p50/p95=null，不造数。
    - 只统计 interject_received 终态项；denied/requeued 不混入（口径含混即失真）。
    - 本端点零写副作用；与 M0 基线（S01：t_ack≈2ms vs t_effect≈2493ms）同口径，
      可直接对照「回执≠生效」的差值演化。
    """
    hq = _human_turn_queue(request)
    return UTF8JSONResponse(
        status_code=200, content={"ok": True, **hq.aggregate_interject_metrics(session_id)}
    )


@router.get("/api/v1/chat/queue/metrics/global")
def queue_interject_metrics_global(request: Request) -> Response:
    """可观测性 M1b（B1）：全局只读端点——跨 session 合并的六桶三口径聚合.

    - 与单 session 端点（Phase3 G2）同一 hq 同一实现（单一事实源）；零写副作用；
      不含逐条 items（合并视图不做 per-session 明细，明细走既有单 session 端点）。
    - window_terminal_cap 标注数据窗口=最近 N 条终态（compact 滚动上限），
      非全历史；n=0 → p50/p95=null 不造数。
    - 鉴权事实同层（M0 评审 B3）：/api/v1 现状=loopback 信任+OriginGuard，
      本端点不扩不降鉴权面。
    """
    hq = _human_turn_queue(request)
    return UTF8JSONResponse(
        status_code=200, content={"ok": True, **hq.aggregate_interject_metrics_global()}
    )


@router.get("/api/v1/chat/stop-state")
def chat_stop_state(session_id: str, request: Request) -> Response:
    """Phase3 G3 只读端点：停止四态组合查询（requested/dispatched_stopped/local_terminated）.

    - 空清单显式返回 no_known_external_side_effects=true（不静默空数组歧义）。
    - external_unknown 可枚举：工具+目标+发起时间+人工核验指引；
      禁 TTL 自动转 confirmed（D5）——确认只走 POST /confirm 人工登记。
    - 状态由真实时间戳组合而来（查询面，非状态机迁移）；run_alive 由
      runner 句柄（后台）+同步活跃登记（双路径，同 cancel 语义）判定。
    """
    from llm_loop.core.loop.side_effects import SideEffectRegistry

    engine = _engine_from(request)
    runner = getattr(engine, "runner", None)

    def _run_alive() -> bool:
        if runner is None:
            return False
        try:
            if runner.get_handle(session_id) is not None:
                return True
            return bool(runner.is_sync_active(session_id))
        except Exception:  # noqa: BLE001 — 查询面不放大异常
            return False

    se = SideEffectRegistry.instance()
    return UTF8JSONResponse(
        status_code=200,
        content={"ok": True, **se.stop_state(session_id, run_alive=_run_alive)},
    )


class StopConfirmRequest(BaseModel):
    session_id: str = Field(min_length=1)
    effect_id: str = Field(min_length=1)
    confirmed_by: str = Field(min_length=1, max_length=60)
    note: str = Field(default="", max_length=200)


@router.post("/api/v1/chat/stop-state/confirm")
def chat_stop_state_confirm(payload: StopConfirmRequest, request: Request) -> Response:
    """Phase3 G3：external_unknown 人工确认登记（幂等；无 TTL 自动确认，D5）."""
    from llm_loop.core.loop.side_effects import SideEffectRegistry

    # P2-5：确认必须通过会话归属校验（会话 A 不能确认会话 B 的副作用）
    ok = SideEffectRegistry.instance().confirm_external(
        payload.effect_id, payload.confirmed_by, payload.note,
        session_id=payload.session_id,
    )
    if not ok:
        return UTF8JSONResponse(
            status_code=404, content={"ok": False, "error": "side_effect_not_found"}
        )
    return UTF8JSONResponse(
        status_code=200,
        content={"ok": True, "effect_id": payload.effect_id, "confirmed_by": payload.confirmed_by},
    )


@router.post("/api/v1/chat/queue/dispatch")
def queue_dispatch(payload: QueueDispatchRequest, request: Request) -> Response:
    """原子领取队首 queued 项（FIFO）：多标签并发领取只有一个成功（幂等收敛）.

    返回冻结事实（message/attachment_facts/model/...），领取方以其发起正式
    /chat/stream 请求（带 queue_id）；无法发起（session_busy 等）时调 release 回滚。
    """
    hq = _human_turn_queue(request)
    # §8.2-2: waiting 窗口内不派发 claim（领取→/chat/stream 只会再被
    # 屏障拒绝）。claimed=None 让前端接力循环本轮停住，恢复后自动续。
    _barrier = _service_restart_barrier(request, "web_queue_dispatch")
    if _barrier is not None:
        _log_barrier_rejection(request, "web_queue_dispatch", _barrier)
        return UTF8JSONResponse(
            content={
                "claimed": None,
                "reason": "service_restart_barrier",
                "restart_barrier": _barrier.to_view(),
            }
        )
    # M0 workspace 绑定（P1-1）：浏览器路径与 server fallback 同约束——以
    # engine.workspace_root 作为 expected_workspace_scope 参与统一原子裁决
    # （scope mismatch 队首阻断 + legacy 条目 identity owner 证明），不得
    # 绕过后台领取约束。
    claimed = hq.dispatch_claim(
        payload.session_id,
        claimed_by="web",
        expected_workspace_scope=str(getattr(_engine_from(request), "workspace_root", "") or "") or None,
    )
    return UTF8JSONResponse(content={"claimed": claimed})


@router.post("/api/v1/chat/queue/release")
def queue_release(payload: QueueReleaseRequest, request: Request) -> Response:
    """外部回滚仅允许机械证明 not_started 的 claim；执行态绝不重新排队."""
    engine = _engine_from(request)
    hq = _human_turn_queue(request)
    state = _queue_claim_state(engine, payload.session_id, payload.queue_id)
    if state != "not_started":
        return UTF8JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "queue_release_not_safe",
                "detail": f"排队项当前机械状态为 {state}，不能证明未执行，拒绝重新排队",
            },
        )
    ok = hq.release(payload.session_id, payload.queue_id)
    return UTF8JSONResponse(content={"ok": ok})


_STATIC_DIR = Path(__file__).resolve().parent / "static"


@router.get("/")
def root() -> Response:
    """服务根路径：默认重定向到 Web V2（/ui/v2，2026-08-20 起默认入口）。

    2026-09-04 弃用 v1（原版 M37 前端）：v2 产物缺失时直接 503，不再回退旧版
    聊天页面（static/index.html 保留不删，但不再服务，避免两套前端混淆）。
    """
    # 与 build_app 挂载逻辑同源：函数内求值（测试可 monkeypatch UI_V2_DIR）
    ui_v2 = Path(os.environ.get("UI_V2_DIR", "") or Path(__file__).resolve().parents[3] / "webui" / "dist")
    if ui_v2.is_dir():
        return RedirectResponse("/ui/v2/", status_code=307)
    # v1 已弃用：产物缺失时返回 503，不再 fallback 旧版前端
    return JSONResponse(
        status_code=503,
        content={
            "error": "frontend_missing",
            "detail": "Web V2 前端产物缺失（webui/dist 不存在），请重新构建：cd webui && npm run build。",
        },
    )


@router.get("/api/info")
def api_info() -> dict:
    """API 信息端点（JSON 服务信息，供程序/调试使用）."""
    from llm_loop.runtime.manifest import health_identity

    identity = health_identity()
    return {
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "build": identity.get("build_identity", {}),
        "endpoints": {
            "POST /api/v1/chat": "对话（body: {message, session_id?, model?}）",
            "GET /api/v1/sessions": "会话列表",
            "DELETE /api/v1/sessions/{session_id}?confirm=true": "删除会话（须确认）",
            "POST /api/v1/sessions/{session_id}/pin": "会话置顶/取消置顶（M56）",
            "GET /api/v1/models": "可用模型列表",
            "GET /api/v1/providers": "Provider/模型本机配置（鉴权控制面）",
            "GET /api/v1/events": "SSE 会话更新事件流（M56 实时刷新）",
            "GET /health": "健康检查",
            "GET /docs": "Swagger 交互文档",
        },
        "usage": "POST /api/v1/chat -H 'Content-Type: application/json' -d '{\"message\": \"你好\"}'",
    }


@router.get("/api/v1/models")
def list_models(request: Request) -> dict:
    """可用模型列表（供前端模型切换下拉，M50）.

    M50（design §六）三端一致性: 候选从 `engine.llm_pool.registry` 自动生成。
    - WEB_MODELS env 保留作**过滤子集**（若设置則只返回其交集; 未设置 = 注册表全量）
    - 零回归: 未配置注册表（仅 L0 单 provider 合成）时行为同现状（返回默认 + 常用档位）
    - current 如实呈现当前会话 override > 引擎默认装配（不伪造可用性）
    """
    import os as _os

    engine = _engine_from(request)
    # model-admin design §6.3.2: default = 当前 live 默认（热切换优先，pool 口径）；
    # 未热切换时回退启动装配模型名（与旧行为一致的裸名/全限定，零回归）。
    pool = getattr(engine, "llm_pool", None)
    default_ref_getter = getattr(pool, "get_default_ref", None)
    default_model = ""
    if callable(default_ref_getter):
        try:
            default_model = str(default_ref_getter() or "").strip()
        except Exception:  # noqa: BLE001 — 展示事实读取失败回退旧口径
            default_model = ""
    if not default_model:
        default_model = getattr(getattr(engine, "llm", None), "model", None) or "deepseek-flash"
    # M50: current 反映当前共享会话的 model_override（若有），否则回退 live 默认。
    # model-admin design §6.3.2: current_source ∈ {"session","default"} 如实标注。
    current = default_model
    current_source = "default"
    try:
        sid = engine.session.get_shared_current()
        if sid and engine.session.exists(sid):
            sess = engine.session.load(sid)
            if sess.model_override:
                current = sess.model_override
                current_source = "session"
    except Exception:  # noqa: BLE001 - 读取 override 失败不阻断（回退默认，如实不伪造）
        pass

    # M50: 从注册表生成候选
    registry = getattr(getattr(engine, "llm_pool", None), "registry", None)
    if registry is None:
        # 零回归回顾: 未注入 model_pool（test 场景）→ 行为同现状。此路径没有
        # registry truth 可判定 availability，因此仍把 current 放入 fallback options。
        configured = _os.environ.get("WEB_MODELS", "").strip()
        names = (
            [m.strip() for m in configured.split(",") if m.strip()]
            if configured
            else ["deepseek-flash", "deepseek-v4-pro"]
        )
        if current not in names:
            names.insert(0, current)
        return {
            "models": names,
            "default": default_model,
            "current": current,
            "current_source": current_source,
            "current_available": True,
            "catalog": [],
        }

    # 拉取所有当前 registry 中实际可用的全限定 'provider/model'。
    all_names: list[str] = []
    for pid, spec in registry.providers.items():
        for mid in spec.models:
            all_names.append(f"{pid}/{mid}")
    # WEB_MODELS 过滤子集（保留交集顺序, 避免跨 provider 冲突）
    configured = _os.environ.get("WEB_MODELS", "").strip()
    if configured:
        wanted = {m.strip() for m in configured.split(",") if m.strip()}
        names = [n for n in all_names if n in wanted]
    else:
        names = all_names

    # current 是会话事实，不等于 availability。裸名若唯一匹配当前可用 registry，
    # 仅做显示规范化；若 provider/model 已被热禁用/删除，则保留原 current 并
    # 显式 current_available=false，绝不自动改写用户 session override，也不把它
    # 重新塞回“可用模型列表”。
    current_available = current in names
    if not current_available:
        matched = next((n for n in names if n.endswith(f"/{current}")), None)
        if matched:
            current = matched
            current_available = True

    catalog: list[dict[str, Any]] = []
    for pid, spec in registry.providers.items():
        for mid, mspec in spec.models.items():
            model_ref = f"{pid}/{mid}"
            if model_ref not in names:
                continue
            capable, control = registry.reasoning_contract(pid, mid)
            efforts = list(getattr(mspec, "reasoning_efforts", ()) or ())
            control_supported = (
                control in {"thinking_type", "chat_template", "always_on_effort"}
                or (control == "legacy" and bool(getattr(mspec, "thinking", False)))
                # ChatGPT Web is browser/provider-owned rather than API-field
                # controlled, but it exposes a qualified visible five-level
                # effort selector.  When the model explicitly declares those
                # levels, LFL Web may offer request-local effort selection; the
                # transport applies/verifies it on the owned browser surface.
                or (control == "provider_owned" and bool(efforts))
            )
            can_disable = control in {"thinking_type", "chat_template"} or (
                control == "legacy" and bool(getattr(mspec, "thinking", False))
            )
            default_effort = getattr(mspec, "reasoning_default_effort", None)
            # model-admin design §6.3.2: 展示名（name 优先，保留既有 web 特例，
            # 空则 None 由前端回退模型 id）+ 输入模态（未声明按 multimodal 推导）。
            display_name = (
                "网页版 GPT"
                if model_ref == "chatgpt-web/web-gpt"
                else "DeepSeek 网页版"
                if model_ref == "deepseek-web/web-deepseek"
                else (str(getattr(mspec, "name", "") or "").strip() or None)
            )
            modalities = list(getattr(mspec, "input_modalities", ()) or ())
            if not modalities:
                modalities = ["text", "image"] if getattr(mspec, "multimodal", False) else ["text"]
            catalog.append(
                {
                    "id": model_ref,
                    "provider": pid,
                    "provider_name": str(getattr(spec, "display_name", "") or "").strip() or pid,
                    "model": mid,
                    "display_name": display_name,
                    "context": int(getattr(mspec, "context", 0) or 0),
                    "max_input_tokens": getattr(mspec, "max_input_tokens", None)
                    or getattr(spec, "max_input_tokens", None),
                    "max_output_tokens": getattr(mspec, "max_tokens", None)
                    or getattr(spec, "max_tokens", None),
                    "cost_tier": str(getattr(mspec, "cost_tier", "") or ""),
                    "multimodal": bool(getattr(mspec, "multimodal", False)),
                    "input_modalities": modalities,
                    "reasoning_capable": bool(capable),
                    "reasoning_control": control,
                    "reasoning_control_supported": control_supported,
                    "reasoning_can_disable": can_disable,
                    "reasoning_efforts": efforts,
                    "reasoning_default_effort": default_effort,
                }
            )
    return {
        "models": names,
        "default": default_model,
        "current": current,
        "current_source": current_source,
        "current_available": current_available,
        "catalog": catalog,
    }


# ── V12-C21 UI-13：运行配置/预算只读投影（权威函数直读；web 侧不重算、不写、无凭据） ──
#
# 权威契约来源：D D9 §5（docs/governance/submissions/20261204-longrun-d9-final-answer-truncation-receipt.md）
# 与 D→D2 已 resolved 回执 16ec7ecf8469。
# - 轮次预算语义层：``overload_exhausted_fact.resolve_round_budget(engine, rounds)``（D 权威函数）；
# - 轮次预算配置来源层：``runtime.resolver.resolve_effective("web").sources``（与语义层**分列**）；
# - 输出预算声明层：路由 client 的 ``max_tokens`` / ``max_tokens_source`` / ``wire_protocol``；
# - 输出预算实际请求解析层：**不重算**（普通请求未持久化）→ ``not_observed``。
# 本端点不提供调整/保存/取消/恢复默认任何写入口；响应不含凭据。
#
# 事实三态（不得互相冒充）：``unknown`` = 事实不可读/不可判定；``None`` = 该层**已声明为空**
# （声明层语义：未声明 → 走 model→provider→global 继承 / 模型默认）；具体值 = 已声明事实。

_BUDGET_UNKNOWN = "unknown"
_BUDGET_MISSING = object()
_BUDGET_MIGRATION_STATES = {
    "historical_default": "historical_default_no_fixed_hard_stop",
    "explicit_env": "explicit_limit_in_effect",
    "invalid_fallback": "bounded_fallback_fail_closed",
    "unknown": "unknown_source_fail_closed",
    "runtime_override": "runtime_override_in_effect",
    "continuation_remaining": "continuation_deducted_from_original",
}
_DECLARED_FACTS_AUTHORITY = "llm_loop.llm.output_budget.declared_output_budget_facts"
_DECLARED_FACTS_KEYS = (
    "model_max_tokens",
    "provider_max_tokens",
    "global_max_tokens",
    "global_explicit",
    "declared_max_tokens",
    "declared_source",
    "explicit",
    "historical_default_value",
    "invalid_inputs",
)


def _budget_str_or_unknown(value: Any) -> str:
    if value is _BUDGET_MISSING:
        return _BUDGET_UNKNOWN
    text = str(value or "").strip()
    return text or _BUDGET_UNKNOWN


def _budget_declared_str(value: Any) -> Any:
    """声明层字符串：属性缺失 → ``unknown``；属性存在且为 None → ``None``（已声明为空）."""
    if value is _BUDGET_MISSING:
        return _BUDGET_UNKNOWN
    if value is None:
        return None
    text = str(value).strip()
    return text or _BUDGET_UNKNOWN


def _budget_declared_int(value: Any) -> Any:
    """声明层整数：缺失 → ``unknown``；``None`` → ``None``（未声明）；非法/非正 → ``unknown``."""
    if value is _BUDGET_MISSING:
        return _BUDGET_UNKNOWN
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return _BUDGET_UNKNOWN
    return value if value > 0 else _BUDGET_UNKNOWN


def _budget_limit_or_unknown(value: Any) -> Any:
    """D 侧 ``max_iterations`` 原样透传：int / ``None``（不设固定硬停）/ ``unknown``."""
    if value is None:
        return None
    if isinstance(value, bool):
        return _BUDGET_UNKNOWN
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return value or _BUDGET_UNKNOWN
    return _BUDGET_UNKNOWN


def _round_budget_projection(engine: Any) -> dict:
    """轮次预算只读投影：语义层（D 权威函数）与配置来源层（resolver）分列."""
    from llm_loop.core.loop.engine_services.overload_exhausted_fact import resolve_round_budget

    facts: dict = {}
    try:
        # rounds 只影响 rounds_used / rounds_remaining；本端点是 settings 层只读投影，
        # 没有权威在途 run 轮次，故这两项**不投影**（不传 0 冒充"预算未消耗"）。
        facts = dict(resolve_round_budget(engine, 0) or {})
    except Exception:  # noqa: BLE001 — 事实不可得即 unknown（fail-closed，不推断）
        facts = {}
    status = _budget_str_or_unknown(facts.get("status"))
    source = _budget_str_or_unknown(facts.get("source"))
    override = facts.get("runtime_override")
    if not isinstance(override, bool):
        override = _BUDGET_UNKNOWN
    if status == "known":
        fixed_hard_stop: Any = True
    elif status == "no_fixed_limit":
        fixed_hard_stop = False
    else:
        fixed_hard_stop = _BUDGET_UNKNOWN
    raw_limit = facts.get("max_iterations", _BUDGET_UNKNOWN) if facts else _BUDGET_UNKNOWN
    config_source: dict = {
        "LLM_MAX_ITERATIONS": _BUDGET_UNKNOWN,
        "LLM_MAX_TOKENS": _BUDGET_UNKNOWN,
        "state": _BUDGET_UNKNOWN,
    }
    try:
        from llm_loop.runtime.resolver import resolve_effective

        sources = dict(getattr(resolve_effective("web"), "sources", {}) or {})
        config_source = {
            "LLM_MAX_ITERATIONS": (
                _budget_str_or_unknown(sources.get("LLM_MAX_ITERATIONS"))
                if sources.get("LLM_MAX_ITERATIONS")
                else "not_configured"
            ),
            "LLM_MAX_TOKENS": (
                _budget_str_or_unknown(sources.get("LLM_MAX_TOKENS"))
                if sources.get("LLM_MAX_TOKENS")
                else "not_configured"
            ),
            "state": "observed",
        }
    except Exception:  # noqa: BLE001 — 配置来源不可判定即 unknown
        pass
    return {
        "status": status,
        "effective_round_budget": _budget_limit_or_unknown(raw_limit),
        "source": source,
        "runtime_override": override,
        "fixed_hard_stop": fixed_hard_stop,
        "migration": {
            "state": _BUDGET_MIGRATION_STATES.get(source, _BUDGET_UNKNOWN),
            "historical_default": source == "historical_default",
            "explicit_limit": source == "explicit_env",
            "fail_closed": source in {"invalid_fallback", "unknown"},
            "runtime_override": source == "runtime_override",
            "continuation_deducted": source == "continuation_remaining",
            "unknown": source not in _BUDGET_MIGRATION_STATES,
        },
        "config_source": config_source,
        "per_run": {
            "rounds_used": "not_projected",
            "rounds_remaining": "not_projected",
            "reason": "settings_level_projection_no_authoritative_active_run",
        },
    }


def _output_budget_projection(engine: Any) -> dict:
    """单次输出预算只读投影：声明层与实际请求解析层分列；实际层不重算。

    声明层优先级与来源不在 web 侧推导（V12-C22 / D15 权威）：
    - 声明值一律取 llm_loop.llm.output_budget.declared_output_budget_facts；
    - 协议必填判据取 output_budget_field_required（与 client 同一实现）；
    - 注册表与默认引用取 web 既有只读权威 provider_admin._runtime_registry /
      _runtime_default_ref；全局声明取 settings.llm_max_tokens 与
      settings.llm_max_tokens_explicit。
    任一输入不可读（属性缺失/读取抛错）即声明事实整块 unknown，不得用 None
    （=已声明为空）冒充。
    """
    from llm_loop.llm.output_budget import (
        declared_output_budget_facts,
        output_budget_field_required,
    )

    from .provider_admin import _runtime_default_ref, _runtime_registry

    client = getattr(engine, "llm", None)
    if client is None:
        # 无路由 client = 声明层事实不可读（unknown），不得冒充"已声明为空"。
        model_label: Any = _BUDGET_UNKNOWN
        client_max_tokens: Any = _BUDGET_UNKNOWN
        client_source: Any = _BUDGET_UNKNOWN
        wire_protocol: Any = _BUDGET_UNKNOWN
    else:
        model_label = _budget_declared_str(getattr(client, "model", _BUDGET_MISSING))
        client_max_tokens = _budget_declared_int(getattr(client, "max_tokens", _BUDGET_MISSING))
        client_source = _budget_declared_str(
            getattr(client, "max_tokens_source", _BUDGET_MISSING)
        )
        wire_protocol = _budget_declared_str(getattr(client, "wire_protocol", _BUDGET_MISSING))
    if wire_protocol == _BUDGET_UNKNOWN:
        # 协议事实不可读即必填判据不可判定（不按协议名自行推断）。
        protocol_field_required: Any = _BUDGET_UNKNOWN
    else:
        protocol_field_required = bool(output_budget_field_required(wire_protocol))
    registry_view: dict = {
        "state": _BUDGET_UNKNOWN,
        "model_ref": _BUDGET_UNKNOWN,
        "model_max_tokens": _BUDGET_UNKNOWN,
        "provider_max_tokens": _BUDGET_UNKNOWN,
    }
    declared_context_window: Any = _BUDGET_UNKNOWN
    model_declared: Any = _BUDGET_MISSING
    provider_declared: Any = _BUDGET_MISSING
    try:
        registry = _runtime_registry(engine)
        ref = _runtime_default_ref(engine)
        providers = dict(getattr(registry, "providers", {}) or {}) if registry is not None else {}
        pid, _sep, mid = ref.partition("/")
        spec = providers.get(pid)
        models = dict(getattr(spec, "models", {}) or {}) if spec is not None else {}
        mspec = models.get(mid)
        if spec is not None or mspec is not None:
            registry_view = {
                "state": "observed",
                "model_ref": ref or _BUDGET_UNKNOWN,
                "model_max_tokens": (
                    _budget_declared_int(getattr(mspec, "max_tokens", _BUDGET_MISSING))
                    if mspec is not None
                    else _BUDGET_UNKNOWN
                ),
                "provider_max_tokens": (
                    _budget_declared_int(getattr(spec, "max_tokens", _BUDGET_MISSING))
                    if spec is not None
                    else _BUDGET_UNKNOWN
                ),
            }
            if spec is not None:
                provider_declared = getattr(spec, "max_tokens", _BUDGET_MISSING)
            if mspec is not None:
                model_declared = getattr(mspec, "max_tokens", _BUDGET_MISSING)
                declared_context_window = _budget_declared_int(
                    getattr(mspec, "context", _BUDGET_MISSING)
                )
    except Exception:  # noqa: BLE001 — 注册表事实不可判定即 unknown
        pass
    settings = getattr(engine, "settings", None)
    global_declared: Any = _BUDGET_MISSING
    global_explicit_declared: Any = _BUDGET_MISSING
    if settings is not None:
        global_declared = getattr(settings, "llm_max_tokens", _BUDGET_MISSING)
        global_explicit_declared = getattr(
            settings, "llm_max_tokens_explicit", _BUDGET_MISSING
        )
    declared_facts: dict = {
        "state": _BUDGET_UNKNOWN,
        "authority": _DECLARED_FACTS_AUTHORITY,
    }
    for _fact_key in _DECLARED_FACTS_KEYS:
        declared_facts[_fact_key] = _BUDGET_UNKNOWN
    if not any(
        value is _BUDGET_MISSING
        for value in (
            model_declared,
            provider_declared,
            global_declared,
            global_explicit_declared,
        )
    ):
        try:
            facts = declared_output_budget_facts(
                model_max_tokens=model_declared,
                provider_max_tokens=provider_declared,
                global_max_tokens=global_declared,
                global_explicit=global_explicit_declared,
            )
            declared_facts = {
                "state": "observed",
                "authority": _DECLARED_FACTS_AUTHORITY,
                **facts,
            }
        except Exception:  # noqa: BLE001 — 权威函数异常即 unknown（不自行兜底推导）
            declared_facts = {
                "state": _BUDGET_UNKNOWN,
                "authority": _DECLARED_FACTS_AUTHORITY,
                **{key: _BUDGET_UNKNOWN for key in _DECLARED_FACTS_KEYS},
            }
    return {
        "declared": {
            "scope": "engine_default_client",
            "model": model_label,
            "client_max_tokens": client_max_tokens,
            "client_max_tokens_source": client_source,
            "wire_protocol": wire_protocol,
            "protocol_field_required": protocol_field_required,
            "registry": registry_view,
            "declared_facts": declared_facts,
        },
        "actual_request_parse": {
            "observed": False,
            "state": "not_observed",
            "reason": "per_request_facts_not_persisted",
            "carrier": ["LLMResponse.output_budget", "overload_exhausted_fact"],
            "fields_when_observed": [
                "output_budget_tokens",
                "output_budget_source",
                "output_budget_explicit",
                "output_budget_bounded_by",
                "output_budget_notes",
                "output_budget_blocked_reason",
                "output_budget_historical_default_not_applied",
            ],
        },
        "context": {
            "declared_context_window": declared_context_window,
            "per_request_input_tokens": _BUDGET_UNKNOWN,
            "per_request_remaining": _BUDGET_UNKNOWN,
            "window_unverified": _BUDGET_UNKNOWN,
        },
        "blocked": _BUDGET_UNKNOWN,
        "cost_cap": {"state": "no_fact_source", "tokens": _BUDGET_UNKNOWN},
        "unknown": True,
    }


@router.get("/api/v1/runtime/budget")
def runtime_budget_projection(request: Request) -> dict:
    """UI-13 运行配置/预算**只读**投影（V12-C21）.

    只读：不写任何状态、不新增写面、不含凭据；权威事实来自 D 侧既有只读函数，
    web 侧不重算预算。响应契约见 ``web/schemas.py`` 的 ``RuntimeBudgetProjection``。
    """
    from llm_loop.timekeeping import system_local_now_iso

    engine = _engine_from(request)
    return {
        "read_only": True,
        "observed_at": system_local_now_iso(),
        "round_budget": _round_budget_projection(engine),
        "output_budget": _output_budget_projection(engine),
        "write_controls": {
            "provided_by_this_endpoint": False,
            "adjust": "not_provided",
            "save": "not_provided",
            "cancel": "not_provided",
            "restore_default": "not_provided",
            "provider_model_max_tokens_write_surface": "/api/v1/providers",
            "round_budget_write_surface": "none_owner_authorized",
        },
    }


@router.get("/health")
def health() -> dict:
    """健康检查：纯服务层探活，不调用 LLM、不含凭证.

    R3: runtime 字段读回启动时落盘的 manifest 摘要（身份+配置指纹）——
    跨区污染诊断（module_repo_root 指向哪个区、端口对不对）秒级完成。
    health_identity() 读回而非实时 compute（identity 含 git subprocess，探活高频不可跑）；
    fail-open：manifest 缺失时返回空 identity 仍可诊断。
    """
    from llm_loop.runtime.manifest import health_identity

    identity = health_identity()
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "build": identity.get("build_identity", {}),
        "knowledge": identity.get("knowledge", {}),
        "identity": identity,
    }


@router.get("/api/v1/architecture_status")
def architecture_status_web(request: Request, session_id: str = "") -> Response:
    """EVO-20260818（spec §5.4.1-2）: 架构状态 web API 通道.

    含 context_usage.cache_health / cache_guard 快照。recent_hit_rate 是成本/展示事实；
    缓存回归以 cache_guard.cache_health 为权威机械口径：仅在同 run 连续轮、
    provider/model/stable_prefix_fp/cache_prefix_epoch/compaction_epoch 均可比、未过 TTL
    且 prompt 非收缩时，绝对 hit tokens 下降才标 regression。fail-open：
    快照异常返回部分字段（error + 空快照），不抛 500。
    """
    engine = _engine_from(request)
    try:
        snap = engine.status.snapshot(session_id=session_id)
        return UTF8JSONResponse(content=snap)
    except Exception as exc:  # noqa: BLE001 — 快照异常 fail-open
        return UTF8JSONResponse(
            content={
                "error": f"architecture_status 快照失败（fail-open）: {exc}",
                "cache_health": None,
                "cache_guard": None,
            },
            status_code=500,
        )


# P0-5（安全审查建议书 2026-10-25 S0-2）: 超长命令的 web 展示上限。
# 审批绑定以 command_sha256 为准（review 必须带匹配的 expected_sha256），
# 因此截断只影响"看到多少"，不影响"批准的是什么"。
_ESC_MAX_DISPLAY_COMMAND = 2000


def _escalation_reviewer_identity(request: Request) -> tuple[str, str, str]:
    """P0-5: 服务端派生审批者身份——绝不信任何客户端自报字段.

    返回 (decided_by, channel, reject_reason):
    - 有效浏览器会话 cookie → ("web:session:<token sha256 前 8 位>", "web_session", "")
    - 仅有 Bearer API key（AI/自动化通道）→ ("", "bearer_api_key", "human_channel_required")
    - 未启用鉴权的本机回环 → ("web:loopback", "loopback_unauthenticated", "")
    - 其余（无法证明人类）→ ("", "unauthenticated", "human_channel_required")
    """
    # R2-3（红队第二轮 #3）：S3-6 双名读取——`__Host-` 前缀会话（Secure 无 Domain
    # 部署）与 legacy `lfl_web_session_v2` 同等采信；只读旧名会把合法浏览器审批
    # 误判为 bearer_api_key → 403。Bearer-only（无有效会话）仍 403 不变。
    token = session_cookie_value(request.cookies)
    sessions = getattr(request.app.state, "web_sessions", None)
    if token and isinstance(sessions, WebSessionStore) and sessions.valid(token):
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]
        return f"web:session:{digest}", "web_session", ""
    if request_authenticated(request):
        # 无有效浏览器会话但通过鉴权 = Bearer API key（AI 通道，不得审批）。
        return "", "bearer_api_key", "human_channel_required"
    if not auth_required() and request_is_trusted_local(request):
        # 未启用鉴权部署的本机回环人工浏览器。残余风险（本机 AI 亦可直连回环）
        # 如实标注 channel，后续以 P2-4 双通道确认为正解。
        return "web:loopback", "loopback_unauthenticated", ""
    return "", "unauthenticated", "human_channel_required"


@router.get("/api/v1/escalation/list")
def escalation_list(request: Request, limit: int = 50, status: str = "", before_id: str = "") -> Response:
    """提权申请列表（只读；EVO-20260923-c58a0bb1 提权闭环 web 端）.

    status 可选过滤（pending/approved/denied/consumed/expired/failed）；响应**永不
    含令牌**（令牌只由 AI 侧 escalation_wait 从存储读取，不经 web 通道）。
    前端轮询此端点驱动弹窗。本地 web（127.0.0.1）默认可信；WEB_AUTH_REQUIRE=1
    时受统一 Bearer 保护（与 evolution 审批一致）。
    P0-5 展示-审批绑定: 每条含 command_sha256 / command_len；超长命令截断
    展示时置 command_truncated=true，审批时 review 仍按完整原文的 sha256
    绑定（expected_sha256 必须等于 command_sha256）。
    R4（M1.1 复审）: before_id 稳定游标——返回比该记录更旧的记录，待审
    超过窗口（limit）时可单调读完；游标记录已消失时从头读（调用方去重）。
    """
    from pathlib import Path

    from llm_loop.tools.escalation import EscalationStore

    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    store = EscalationStore(base / "audit" / "escalation_requests.json")
    try:
        items = store.list(status=status or "", limit=limit, before_id=before_id)
        pending = store.pending_count()
    except (OSError, ValueError):  # noqa: PERF203 — 统一 503 出口
        # ESC-08（FR-08）: 存储损坏/权限/IO 错误必须如实 503——伪装成 200 空列表
        # 会让审批者误以为"没有待审"，静默漏批/漏拒。路径/IO 细节只入服务端日志。
        logger.warning("提权审批存储读取失败", exc_info=True)
        return JSONResponse(
            content={"error": "审批存储读取失败（详情见服务端日志）", "requests": None, "pending_count": None},
            status_code=503,
        )
    for item in items:
        command = item.get("command")
        if isinstance(command, str) and len(command) > _ESC_MAX_DISPLAY_COMMAND:
            item["command"] = command[:_ESC_MAX_DISPLAY_COMMAND]
            item["command_truncated"] = True
        else:
            item["command_truncated"] = False
    return JSONResponse(content={"requests": items, "pending_count": pending})


@router.get("/api/v1/escalation/detail")
def escalation_detail(request: Request, id: str = "") -> Response:
    """提权申请完整材料详情（ESC-05 / FR-05）.

    列表端点为面板体积截断长命令；审批者"看到多少"直接决定"能否负责任地
    批准"。本端点返回**未截断**完整命令原文 + 命令哈希 + 长度，供前端
    "查看完整命令"入口拉取；审批绑定仍以 command_sha256 为准（review 端点
    expected_sha256 校验不变）。只读、永不返回令牌。
    """
    from pathlib import Path

    from llm_loop.tools.escalation import EscalationStore

    rid = (id or "").strip()
    if not rid:
        return JSONResponse(content={"error": "缺少 id 参数"}, status_code=400)
    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    store = EscalationStore(base / "audit" / "escalation_requests.json")
    try:
        rec = store.get(rid)
    except (OSError, ValueError):  # noqa: PERF203 — 统一 503 出口
        # ESC-08 同语义：存储故障如实 503，不伪装"不存在"；细节只入日志。
        logger.warning("提权审批存储读取失败（detail）", exc_info=True)
        return JSONResponse(content={"error": "审批存储读取失败（详情见服务端日志）"}, status_code=503)
    if rec is None:
        return JSONResponse(content={"error": f"请求不存在: {rid}"}, status_code=404)
    return JSONResponse(
        content={
            "id": rec.get("id", ""),
            "tool_name": rec.get("tool_name", ""),
            "command": rec.get("command", ""),  # 完整原文，不截断
            "command_sha256": rec.get("command_sha256", ""),
            "command_len": rec.get("command_len", len(rec.get("command", "") or "")),
            "justification": rec.get("justification", ""),
            "status": rec.get("status", ""),
            "created_at": rec.get("created_at", ""),
            "session_id": rec.get("session_id", ""),
            "origin_run_generation": rec.get("origin_run_generation", ""),
            "origin_goal_id": rec.get("origin_goal_id", ""),
            "_sig_unverified": bool(rec.get("_sig_unverified")),
            "request_kind": rec.get("request_kind", "command"),
            # EVO-20261127-dd37be50: 终态签发失败的原因与时刻（仅 failed 记录有值）。
            "last_issue_error": rec.get("last_issue_error", ""),
            "issue_failed_at": rec.get("issue_failed_at", ""),
            **({"host_request": rec.get("host_request", {})} if rec.get("host_request") else {}),
        }
    )


def _decide_escalation_with_host_verify(
    request: Request, store: Any, payload: Any, record: dict,
    decided_by: str, channel: str, expected: str, host_grant_id: str,
    base: Any, audit: Any, command_sha256: str,
) -> tuple[dict | None, str] | Response:
    """Keep protected Host issuance separate from the existing review route."""
    from llm_loop.tools.escalation import (
        ISSUE_FAIL_REASON_DEFAULT_HINT,
        ISSUE_FAIL_REASON_HINTS,
        ISSUE_FAILED_REASON_PREFIX,
        WITNESS_KIND,
    )

    issue_verify = None
    if (
        record.get("request_kind") in ("verify_receipt", "obligation_settle", WITNESS_KIND)
        and payload.decision == "approved"
    ):
        authority = getattr(getattr(request.app.state, "engine", None), "host_verify_authority", None)
        if authority is None or getattr(authority, "audit_dir", None) != (base / "audit").resolve():
            audit("host_verify_unavailable", decided_by=decided_by, channel=channel)
            return JSONResponse({"error": "host_verify_unavailable"}, status_code=503)

        def _issue_verify(row: dict) -> str:
            if row.get("request_kind") == "obligation_settle":
                return authority.settle_issue(row, approver=decided_by)
            return authority.issue(row, approver=decided_by)

        issue_verify = _issue_verify
    try:
        decided, reason = store.decide(
            payload.id, payload.decision, decided_by=decided_by,
            channel=channel, note=payload.note, ttl_minutes=payload.ttl_minutes,
            expected_sha256=expected, host_grant_id=host_grant_id,
            issue_verify=issue_verify,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        # 非终态分支。Host 的 IssueVerifyError 已由 store 在锁内转成终态 failed 并以
        # 返回值表达，不会走到这里；这里只剩环境类异常——账本不可读写、凭证目标不安全
        # 等 OSError，或状态文件损坏的 ValueError。异常发生在落盘之前，记录未被改写，
        # 申请仍是 pending；审计 outcome 沿用历史名称以保持日志连续性。
        logger.warning("Host verify receipt issue rejected: %s", exc)
        audit("host_verify_issue_failed", decided_by=decided_by, channel=channel,
              command_sha256=command_sha256, detail=str(exc)[:200])
        return JSONResponse(
            {
                "error": "host_verify_issue_failed",
                "detail": str(exc)[:200],
                "status": "pending",
                "retry_hint": "签发未完成，记录未被改写，申请仍是待审批：可稍后重试批准，或拒绝该申请。",
            },
            status_code=409,
        )
    if decided is None and reason.startswith(ISSUE_FAILED_REASON_PREFIX):
        # 终态分支（EVO-20261127-dd37be50）: Host 判定该申请的签发材料不可成立。store 已在
        # 同一把锁内把申请落为终态 failed（原因可见、离开待审队列、未签发任何凭证），这里
        # 如实回执原因与去向——人工不必再批同一申请，AI 侧 escalation_wait 同步拿到失败。
        # 审计：此处 host_verify_issue_failed（escalation_review_log.jsonl）记人工批准的
        # 尝试结果；store 另写 issue_failed（escalation_log.jsonl）记状态迁移，两处勿相加。
        detail = reason[len(ISSUE_FAILED_REASON_PREFIX):].lstrip(": ").strip()
        audit("host_verify_issue_failed", decided_by=decided_by, channel=channel,
              command_sha256=command_sha256, detail=detail)
        return JSONResponse(
            {
                "error": ISSUE_FAILED_REASON_PREFIX,
                "detail": detail,
                "reason_hint": ISSUE_FAIL_REASON_HINTS.get(detail, ISSUE_FAIL_REASON_DEFAULT_HINT),
                "status": "failed",
                "retry_hint": (
                    "该申请已标记为签发失败，AI 侧会收到原因，请不要重复批准。"
                    "如仍需合并：由来源会话核对 lane 与 main 后重做 merge_review_start，"
                    "再重新 verify_receipt_request。"
                ),
            },
            status_code=409,
        )
    return decided, reason


def _enqueue_escalation_resume(request: Request, store: Any, rec: dict) -> None:
    """审批批准 → 单一可信 helper 唤醒原 owner（有界幂等；不含执行授权）。"""
    from llm_loop.config import _raw_env
    from llm_loop.tools.escalation import resume_enqueue_once

    audit_dir = Path(_raw_env("LFL_DATA_DIR", preserve_raw=True) or Path(__file__).resolve().parents[3] / "data") / "audit"
    if resume_enqueue_once(store, _human_turn_queue(request), rec, audit_dir=str(audit_dir)) == "enqueued":
        _poke_queue_fallback(request, str(rec.get("session_id") or ""))


def _check_expected_sha256(payload: Any, command_sha256: str) -> dict | None:
    """P0-5 展示-审批绑定：返回错误投影 dict 或 None（校验通过）。"""
    expected = (getattr(payload, "expected_sha256", "") or "").strip().lower()
    if not expected:
        return {"outcome": "missing_expected_sha256", "error": "missing_expected_sha256",
                "detail": "审批请求必须携带 expected_sha256（= 列表/详情返回的 command_sha256），确保批准的就是展示给审批者的命令。",
                "status_code": 400}
    if expected != command_sha256.lower():
        return {"outcome": "stale_review", "error": "stale_review",
                "detail": "expected_sha256 与当前待审记录不一致（命令已变化或视图过期），请重新打开详情后再审批。",
                "status_code": 409}
    return None


@router.post("/api/v1/escalation/review")
async def escalation_review(request: Request) -> Response:
    """web 提权审批（人工决定端点；批准 = 铸造一次性令牌，拒绝 = 记录理由）.

    请求体见 schemas.EscalationReviewRequest；幂等约束: 仅 pending 可决，
    重复审批返回 409 语义（fail-closed 到首个决定）。

    P0-5（安全审查建议书 2026-10-25 S0-2）人工因子修复:
    - decided_by 服务端派生（浏览器会话 → web:session:<指纹>；未启用鉴权的
      本机回环 → web:loopback）；请求体任何自报身份（decided_by/reviewer）
      一律忽略，仅审计记 client_claimed_by（不采信）。
    - Bearer API key（AI/自动化通道）不得审批 → 403 human_channel_required。
    - 展示-审批绑定（防 TOCTOU）: expected_sha256 必填且须等于待审记录的
      command_sha256，否则 409 stale_review（提示重新打开详情）。
    """
    from pathlib import Path

    from llm_loop.tools.escalation import WITNESS_KIND, EscalationStore
    from llm_loop.web.schemas import EscalationReviewRequest

    try:
        payload = EscalationReviewRequest.model_validate_json(await request.body())
    except Exception as exc:  # noqa: BLE001 — 参数校验失败统一 400
        return JSONResponse(content={"error": f"参数校验失败: {exc}"}, status_code=400)

    remote_addr = request.client.host if request.client else ""
    client_claimed_by = (payload.decided_by or payload.reviewer or "").strip()[:200]

    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    audit_file = base / "audit" / "escalation_review_log.jsonl"

    def _audit(outcome: str, *, decided_by: str, channel: str, command_sha256: str = "", detail: str = "") -> None:
        # P0-5 审计补全: 身份/通道/命令哈希/来源地址；写失败不阻断主流程但要告警
        # （store 侧另有 escalation_log.jsonl 双写）。
        audit_line = {
            "ts": system_local_now().isoformat(),
            "action": "ESCALATION_REVIEW_WEB",
            "id": payload.id,
            "decision": payload.decision,
            "note": payload.note,
            "decided_by": decided_by,
            "channel": channel,
            "command_sha256": command_sha256,
            "remote_addr": remote_addr,
            "outcome": outcome,
        }
        if detail:
            audit_line["detail"] = detail[:300]
        if client_claimed_by:
            audit_line["client_claimed_by"] = client_claimed_by  # 客户端自报，一律不采信
        try:
            audit_file.parent.mkdir(parents=True, exist_ok=True)
            with audit_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(audit_line, ensure_ascii=False) + "\n")
        except OSError:
            logger.warning("提权审批审计写失败（不阻断主流程）", exc_info=True)

    # ── P0-5 人类因子: 服务端派生身份；AI 通道（Bearer-only）一律 403 ──
    decided_by, channel, reject_reason = _escalation_reviewer_identity(request)
    if reject_reason:
        _audit("rejected_human_channel_required", decided_by="", channel=channel)
        return JSONResponse(
            content={
                "error": reject_reason,
                "detail": "提权审批必须来自人类浏览器会话；Bearer API key（AI/自动化通道）不得审批。",
            },
            status_code=403,
        )

    store = EscalationStore(base / "audit" / "escalation_requests.json")
    rec = store.get(payload.id)
    if rec is None:
        _audit("not_found", decided_by=decided_by, channel=channel)
        return JSONResponse(content={"error": f"请求不存在: {payload.id}"}, status_code=404)

    # ── DESIGN-20261114（Deepin P0）: host-grant 类审批的人类因子强化 ──
    # loopback 免认证部署下 web:loopback 对本类**不满足**人类授权要求
    # （本机任何进程都可直连回环，loopback 不能自批）；必须持有有效浏览器
    # 登录会话（web_session 通道）。灾难命令类审批语义不变。
    if rec.get("request_kind") in ("host_grant", "verify_receipt", "obligation_settle", WITNESS_KIND) and channel != "web_session":
        _audit(
            "rejected_human_auth_required",
            decided_by=decided_by,
            channel=channel,
            command_sha256=str(rec.get("command_sha256") or ""),
        )
        return JSONResponse(
            content={
                "error": "human_auth_required",
                "detail": (
                    "host-grant（沙盒外路径授权）审批必须来自已登录的浏览器会话；"
                    "loopback 未登录或 Bearer API 通道不能自批。请先在浏览器访问 "
                    "/login 显式登录（需已配置 WEB_LOGIN_PASSWORD_HASH）后重试。"
                ),
            },
            status_code=403,
        )

    # ── P0-5 展示-审批绑定: expected_sha256 必填且等于待审记录 command_sha256 ──
    command_sha256 = str(rec.get("command_sha256") or "")
    stale = _check_expected_sha256(payload, command_sha256)
    if stale is not None:
        _audit(stale["outcome"], decided_by=decided_by, channel=channel,
               command_sha256=command_sha256, detail=stale.get("detail", ""))
        return JSONResponse(content={"error": stale["error"], "detail": stale["detail"]}, status_code=stale["status_code"])
    expected = (getattr(payload, "expected_sha256", "") or "").strip().lower()

    # ── DESIGN-20261114（Deepin P0）: host-grant 批准 → 先签发持久 grant 再落决定 ──
    # 顺序: issue（可被审计/撤销）→ decide(host_grant_id=...)；decide 冲突时撤销
    # 孤儿 grant（fail-closed）。崩溃窗口内产生的孤儿 grant 不被任何记录引用，
    # AI 侧拿不到 grant_id，按 ttl 自然过期（审计链有 issue 记录）。
    host_grant_id = ""
    grant_store = None
    host_request = rec.get("host_request") if rec.get("request_kind") == "host_grant" else None
    if isinstance(host_request, dict) and host_request and payload.decision == "approved":
        from llm_loop.tools.escalation import HostCapabilityGrantStore, host_grant_store_home

        # P0-1（2026-11-14）：构造移入 fail-closed——账本 home 不安全/不可达
        # （env 污染、路径重叠等）时签发不可完成，决定不落盘（503）。
        try:
            grant_store = HostCapabilityGrantStore(host_grant_store_home())
        except Exception as exc:  # noqa: BLE001 — 账本不可用=审批不可完成
            _audit(
                "host_grant_issue_failed",
                decided_by=decided_by, channel=channel,
                command_sha256=command_sha256, detail=repr(exc)[:300],
            )
            return JSONResponse(
                content={
                    "error": "host_grant_issue_failed",
                    "detail": f"授权账本不可用（fail-closed，决定未落盘）: {exc}",
                },
                status_code=503,
            )
        try:
            grant = grant_store.issue(
                tool_name=str(rec.get("tool_name") or "execute_command"),
                canonical_path=str(host_request.get("host_canonical_path", "")),
                operation=str(host_request.get("host_operation", "")),
                requester_session_id=str(host_request.get("host_session_id", "")),
                ttl_s=max(1, min(int(host_request.get("host_ttl_s", 600) or 600), 600)),
                approver_identity=decided_by,
                request_binding={
                    "command_sha256": str(host_request.get("host_command_sha256", "")),
                    "cwd": str(host_request.get("host_cwd", "")),
                    "file_sha256": str(host_request.get("host_file_sha256", "")),
                    "request_id": str(payload.id),
                },
            )
            host_grant_id = str(grant.get("grant_id", ""))
        except Exception as exc:  # noqa: BLE001 — 签发失败=审批不可完成（fail-closed）
            _audit(
                "host_grant_issue_failed",
                decided_by=decided_by, channel=channel,
                command_sha256=command_sha256, detail=repr(exc)[:300],
            )
            return JSONResponse(
                content={
                    "error": "host_grant_issue_failed",
                    "detail": f"持久授权签发失败（fail-closed，决定未落盘）: {exc}",
                },
                status_code=503,
            )

    outcome = _decide_escalation_with_host_verify(
        request, store, payload, rec, decided_by, channel, expected,
        host_grant_id, base, _audit, command_sha256,
    )
    if isinstance(outcome, Response):
        return outcome
    rec, reason = outcome
    if rec is None:
        if host_grant_id and grant_store is not None:
            # decide 失败（冲突/状态漂移）→ 撤销孤儿 grant，杜绝批准外泄漏
            try:
                grant_store.revoke(
                    host_grant_id, revoked_by=f"web:review-conflict:{payload.id}"
                )
            except Exception:  # noqa: BLE001 — 撤销失败仅告警（ttl 兜底过期）
                logger.warning("孤儿 host-grant 撤销失败（ttl 兜底）", exc_info=True)
        code = 404 if "不存在" in reason else 409
        _audit(
            "conflict", decided_by=decided_by, channel=channel,
            command_sha256=command_sha256, detail=reason,
        )
        return JSONResponse(content={"error": reason}, status_code=code)
    _audit("decided", decided_by=decided_by, channel=channel, command_sha256=command_sha256)
    # 审批→接续（P0-C 依赖事件收口）：approved 时经单一可信 helper 对
    # requester 会话发一条有界幂等唤醒（受管等待登记 + 令牌未真实过期 +
    # 来源 Goal active + owner 未切换全部满足才入队；队列 receipt 幂等去重；
    # 重启由 recovery tick 用同一 helper 补扫）。唤醒失败不阻断审批回执——
    # recovery tick 下一轮巡查补发。
    if payload.decision == "approved" and (rec.get("session_id") or ""):
        try:
            _enqueue_escalation_resume(request, store, rec)
            _audit("approval_resume", decided_by=decided_by, channel=channel,
                   command_sha256=command_sha256)
        except Exception:  # noqa: BLE001 — 唤醒失败由 recovery tick 补发
            logger.warning("escalation resume enqueue failed for %s", payload.id, exc_info=True)
    return JSONResponse(content={"ok": True, "request": rec})


@router.get("/api/v1/evolution/list")
def evolution_list(request: Request, limit: int = 30, status: str = "") -> Response:
    """演进建议列表（只读——web 审批状态展示数据源；Approval UX v2 批 1）.

    status 可选过滤（pending_review/accepted/rejected/executed）；返回摘要
    （content 前 120 字）+ impact_hint（影响面），完整内容走 detail 端点（懒加载）。
    """
    from pathlib import Path

    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    f = base / "audit" / "evolution_suggestions.jsonl"
    out = []
    if f.exists():
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:  # noqa: BLE001 — 单行坏数据跳过
                    continue
                if status and d.get("status") != status:
                    continue
                content = d.get("content") or ""
                impact_files = d.get("impact_files") or []
                impact_hint = ", ".join(impact_files[:5]) if impact_files else (
                    (d.get("impact_scope") or "")[:120] or content[:120]
                )
                out.append({
                    "id": d.get("id", ""),
                    "ts": d.get("ts", ""),
                    "status": d.get("status", ""),
                    "priority": d.get("priority", ""),
                    "requires_human": bool(d.get("requires_human")),
                    "session_id": d.get("session_id", ""),  # 窄上下文版：建议来源会话投影
                    "content": content[:120],  # 摘要；全文走 detail 端点
                    "impact_hint": impact_hint,
                    "rejected_reason": d.get("rejected_reason", ""),
                    "reviewed_at": d.get("reviewed_at", ""),
                    "executed_at": d.get("executed_at"),
                    "verified_at": d.get("verified_at"),
                })
        except OSError:
            pass  # 建议文件读取失败 fail-open（返回已收集条目，日志由上层审计兜底）
    out.sort(key=lambda x: x["ts"], reverse=True)
    return JSONResponse(content={"suggestions": out[:limit], "count": len(out)})


@router.get("/api/v1/evolution/detail")
def evolution_detail(request: Request, id: str = "") -> Response:
    """演进建议详情（Approval UX v2 批 1: 完整内容懒加载，列表只回摘要）."""
    from pathlib import Path

    if not id:
        return UTF8JSONResponse(status_code=400, content={"error": "invalid_params", "detail": "id 必填。"})
    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    f = base / "audit" / "evolution_suggestions.jsonl"
    if not f.exists():
        return UTF8JSONResponse(status_code=404, content={"error": "not_found", "detail": "建议文件不存在"})
    try:
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if d.get("id") == id:
                return JSONResponse(content={
                    "id": d.get("id", ""),
                    "ts": d.get("ts", ""),
                    "status": d.get("status", ""),
                    "priority": d.get("priority", ""),
                    "requires_human": bool(d.get("requires_human")),
                    "session_id": d.get("session_id", ""),  # 窄上下文版：建议来源会话投影
                    "scope": d.get("scope", "global"),
                    "content": d.get("content", ""),
                    "evidence": d.get("evidence", ""),
                    "impact_scope": d.get("impact_scope", ""),
                    "impact_files": d.get("impact_files") or [],
                    "rejected_reason": d.get("rejected_reason", ""),
                    "reviewed_at": d.get("reviewed_at", ""),
                    "executed_at": d.get("executed_at", ""),
                    "verified_at": d.get("verified_at", ""),
                    "reason_history": d.get("reason_history") or [],
                })
        return UTF8JSONResponse(status_code=404, content={"error": "not_found", "detail": f"未找到 {id}"})
    except OSError:
        return UTF8JSONResponse(status_code=500, content={"error": "read_failed", "detail": "建议文件读取失败。"})


def _log_web_review(
    evo_id: str,
    decision: str,
    ok: bool,
    *,
    data_dir: str | Path,
    note: str = "",
    reason: str = "",
    suggestion_session_id: str = "",
) -> None:
    """web 面板审批动作审计行（EVO-20260918-d1182270: 人工决策写可检索事实）.

    追加 JSONL 到 data/audit/evolution_review_log.jsonl，行内含 action=EVO_REVIEW_WEB + 建议 id，
    AI 侧（search_files content="EVO_REVIEW_WEB"）可直接定位人工何时批了什么；
    fail-open：审计写入失败不影响审批回执本身。
    """

    try:
        base = Path(data_dir).expanduser().resolve()
        audit_dir = base / "audit"
        audit_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": system_local_now().isoformat(),
            "source": "web_panel",
            "action": "EVO_REVIEW_WEB",
            "id": evo_id,
            "decision": decision,
            "ok": bool(ok),
            "reason": reason,
            "note": note,
            "suggestion_session_id": suggestion_session_id,
        }
        with (audit_dir / "evolution_review_log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass  # fail-open（DFX-REL-06）


def _suggestion_session_id(store: Any, evo_id: str) -> str:
    """建议的来源会话 id（只读投影；缺失/异常一律空串，不影响审批主流程）。"""

    try:
        cur = _find_suggestion(store, evo_id)
    except Exception:  # noqa: BLE001 — 投影字段失败不得拖垮审批
        return ""
    if not cur:
        return ""
    return str(cur.get("session_id") or "")


@router.post("/api/v1/evolution/review")
def evolution_review(payload: EvolutionReviewRequest, request: Request) -> Response:
    """web 演进建议审批（EVO-20260818: 用户要求审批按钮，替代仅飞书/CLI）.

    body: {"id": "EVO-xxx", "decision": "accepted|rejected", "reason": "可选"}
    复用 feishu/approval.py 的 approve/reject（状态机+幂等+flock 锁）；
    accepted 且 EVOLVE_LOCAL_EXEC 允许 → 自动触发执行（与飞书/CLI 行为一致）。
    安全: 本地 web（127.0.0.1）默认可信；WEB_AUTH_REQUIRE=1 时受 Bearer 保护。
    """
    engine = _engine_from(request)
    store = _evolution_store_from(engine)
    if store is None:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "evolve_disabled", "detail": "演进功能未启用（EVOLVE_ENABLED=0）。"},
        )
    evo_id = (payload.id or "").strip()
    decision = (payload.decision or "").strip()
    reason = (payload.reason or "").strip()
    if not evo_id or decision not in {"accepted", "rejected"}:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_params", "detail": "id 必填，decision 须为 accepted/rejected。"},
        )
    if decision == "rejected" and not reason:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "reason_required", "detail": "拒绝须提供理由（Approval UX v2 批 1: 拒绝理由必填留痕）。"},
        )
    # 方案A（EVO-20260929）: exec_override 仅对 accepted 合法（拒绝无执行可言）
    if payload.exec_override and decision != "accepted":
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_params", "detail": "exec_override 仅用于 accepted。"},
        )
    # Approval UX v2 批 1（验证清单 #9）: 涉边界项单条批准需额外确认标志（extra_confirm）；
    # 方案A: exec_override（人工显式授权自动执行）等价并强于 extra_confirm——授权即确认。
    if decision == "accepted":
        cur_for_confirm = _find_suggestion(store, evo_id)
        if (
            cur_for_confirm is not None
            and bool(cur_for_confirm.get("requires_human"))
            and not (payload.extra_confirm or payload.exec_override)
        ):
            return UTF8JSONResponse(
                status_code=409,
                content={
                    "error": "confirm_required",
                    "detail": "涉边界项（requires_human）批准须额外确认（extra_confirm=true）。",
                    "requires_human": True,
                },
            )
    # Approval UX v2 批 1: 乐观锁 CAS——expected_status 不匹配 → 409 提示刷新（防双端状态竞争）
    if payload.expected_status:
        cur_for_cas = _find_suggestion(store, evo_id)
        if cur_for_cas is None:
            return UTF8JSONResponse(status_code=404, content={"error": "not_found", "detail": f"未找到 {evo_id}"})
        if cur_for_cas.get("status") != payload.expected_status:
            return UTF8JSONResponse(
                status_code=409,
                content={
                    "error": "status_conflict",
                    "detail": f"状态已变（期望 {payload.expected_status}，当前 {cur_for_cas.get('status')}），已刷新。",
                    "current_status": cur_for_cas.get("status"),
                },
            )
    try:
        if decision == "accepted":
            ok, resp, reviewed = approve(store, evo_id, exec_override=payload.exec_override)
            if ok and reviewed:
                from llm_loop.introspection.evolution_exec import maybe_auto_execute_from_engine

                cur = _find_suggestion(store, evo_id)
                if cur is not None:
                    try:
                        resp += "\n" + maybe_auto_execute_from_engine(engine, store, cur)
                    except Exception as exc:  # noqa: BLE001 — 执行触发失败不影响审批
                        resp += f"\n⚠️ 自动执行触发异常：{type(exc).__name__}"
        else:
            ok, resp = reject(store, evo_id, reason)
    except Exception as exc:  # noqa: BLE001 — 审批异常如实回执
        _log_web_review(
            evo_id,
            decision,
            False,
            data_dir=_web_data_dir(engine),
            note=f"异常: {type(exc).__name__}: {exc}",
            reason=reason,
            suggestion_session_id=_suggestion_session_id(store, evo_id),
        )
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "review_failed", "detail": f"审批异常: {type(exc).__name__}: {exc}"},
        )
    # 人工审批落可检索审计行 + 回执带新状态（EVO-20260918-d1182270: 面板反馈闭环）
    new_status = ""
    session_id = ""
    cur_after = _find_suggestion(store, evo_id)
    if cur_after is not None:
        new_status = str(cur_after.get("status") or "")
        session_id = str(cur_after.get("session_id") or "")
    _log_web_review(
        evo_id,
        decision,
        bool(ok),
        data_dir=_web_data_dir(engine),
        note=resp,
        reason=reason,
        suggestion_session_id=session_id,
    )
    return UTF8JSONResponse(
        content={"ok": ok, "message": resp, "id": evo_id, "new_status": new_status, "session_id": session_id},
        status_code=200 if ok else 400,
    )


@router.post("/api/v1/evolution/review-batch")
async def evolution_review_batch(request: Request) -> Response:
    """演进建议批量审批（Approval UX v2 批 1）.

    body: {"items": [{"id","decision","reason","expected_status"}], "decision":"accepted|rejected"}
    服务端硬校验：跳过 requires_human=true（涉边界必须单条审批）+ 拒绝理由必填；
    逐条独立事务（成功 n / 失败 m，不整体回滚）。
    """
    engine = _engine_from(request)
    store = _evolution_store_from(engine)
    if store is None:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "evolve_disabled", "detail": "演进功能未启用（EVOLVE_ENABLED=0）。"},
        )
    try:
        body = await request.json() if hasattr(request, "json") else {}
    except Exception:  # noqa: BLE001
        body = {}
    items = body.get("items") or []
    default_decision = (body.get("decision") or "").strip()
    # 方案A EVO-20260929 / EVO-20261018-f5f7580a：人工逐条显式授权可随批量下传
    # （顶层默认，条目可覆盖）。此前批量只置 accepted，档位 0 下永远到不了 executing。
    raw_default_override = body.get("exec_override", False)
    if not isinstance(raw_default_override, bool):
        # 授权标志必须严格布尔：JSON 的 "false"/0/null 之类真值强转会变成"想拒绝实际授权"。
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_params", "detail": "exec_override 必须为布尔。"},
        )
    default_override = raw_default_override
    if not items or default_decision not in {"accepted", "rejected"}:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_params", "detail": "items 必填且 decision 须为 accepted/rejected。"},
        )
    results: list[dict] = []
    ok_count = fail_count = 0
    for it in items:
        evo_id = str(it.get("id") or "").strip()
        decision = str(it.get("decision") or default_decision).strip()
        reason = str(it.get("reason") or "").strip()
        expected = str(it.get("expected_status") or "").strip()
        raw_item_override = it.get("exec_override", default_override)
        if not isinstance(raw_item_override, bool):
            results.append({"id": evo_id, "ok": False, "message": "exec_override 必须为布尔", "session_id": ""})
            fail_count += 1
            continue
        exec_override = raw_item_override
        if not evo_id or decision not in {"accepted", "rejected"}:
            results.append({"id": evo_id, "ok": False, "message": "参数非法", "session_id": ""})
            fail_count += 1
            continue
        # 服务端硬校验：涉边界跳过（禁止批量）
        cur = _find_suggestion(store, evo_id)
        sid = str((cur or {}).get("session_id") or "")
        if cur is not None and bool(cur.get("requires_human")):
            results.append({"id": evo_id, "ok": False, "message": "涉边界（requires_human），须单条审批", "skipped": True, "session_id": sid})
            fail_count += 1
            continue
        # CAS 乐观锁
        if expected and cur is not None and cur.get("status") != expected:
            results.append({"id": evo_id, "ok": False, "message": f"状态冲突（期望 {expected}，当前 {cur.get('status')}）", "session_id": sid})
            fail_count += 1
            continue
        try:
            if decision == "accepted":
                ok, resp, reviewed = approve(store, evo_id, exec_override=exec_override)
                if ok and reviewed:
                    # EVO-20261018：批量路径此前只置 accepted、从不触发执行推进，与单条审批
                    # 行为分叉（单条在 approve 后调 maybe_auto_execute_from_engine）。此处对齐。
                    from llm_loop.introspection.evolution_exec import maybe_auto_execute_from_engine

                    cur_after = _find_suggestion(store, evo_id)
                    if cur_after is not None:
                        try:
                            resp += "\n" + maybe_auto_execute_from_engine(engine, store, cur_after)
                        except Exception as exc:  # noqa: BLE001 — 执行触发失败不影响审批
                            resp += f"\n⚠️ 自动执行触发异常：{type(exc).__name__}"
            else:
                if not reason:
                    results.append({"id": evo_id, "ok": False, "message": "拒绝须提供理由", "session_id": sid})
                    fail_count += 1
                    continue
                ok, resp = reject(store, evo_id, reason)
            results.append({"id": evo_id, "ok": bool(ok), "message": resp, "session_id": sid})
            _log_web_review(
                evo_id,
                decision,
                bool(ok),
                data_dir=_web_data_dir(engine),
                note=resp,
                reason=reason,
                suggestion_session_id=sid,
            )  # EVO-20260918-d1182270
            ok_count += bool(ok)
            fail_count += not ok
        except Exception as exc:  # noqa: BLE001 — 单条失败不影响其余
            _log_web_review(
                evo_id,
                decision,
                False,
                data_dir=_web_data_dir(engine),
                note=f"异常: {type(exc).__name__}: {exc}",
                reason=reason,
                suggestion_session_id=sid,
            )
            results.append({"id": evo_id, "ok": False, "message": f"异常: {type(exc).__name__}: {exc}", "session_id": sid})
            fail_count += 1
    return UTF8JSONResponse(
        content={"ok_count": ok_count, "fail_count": fail_count, "results": results},
        status_code=200,
    )


_SESSION_ID_SHAPE = re.compile(r"^[0-9a-fA-F-]{8,64}$")


@router.get("/api/v1/evolution/session-locator")
def evolution_session_locator(request: Request, session_id: str = "") -> Response:
    """定位建议来源会话所在工作区（只读、fail-open）.

    只做 isfile 探测：<sessions_dir>/<workspace_id>/<sid>.json；不枚举目录、不解析会话，
    避免大目录 list_sessions_in 的开销与副作用。形状校验先挡住路径穿越。
    """
    sid = (session_id or "").strip()
    if not _SESSION_ID_SHAPE.fullmatch(sid):
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_params", "detail": "session_id 形状非法。"},
        )
    try:
        engine = _engine_from(request)
        settings = getattr(engine, "settings", None)
        # 语义与原 `getattr(settings, "sessions_dir")` 等价：settings 为 None 时
        # 两版都会在本 try 内抛错 ⇒ 被下方 `except Exception` 捕获 ⇒ 同样 fail-open。
        # 改成属性访问是为了解除 R9 棘轮的 B009（常量属性名的 getattr）；
        # 显式 None 检查供 pyright narrowing（Optional 成员访问），抛错仍被
        # 下方 except Exception 捕获 ⇒ fail-open 路径不变。
        if settings is None:
            raise RuntimeError("engine.settings is None")
        sessions_dir = Path(settings.sessions_dir).expanduser()
        store = getattr(engine, "workspace_store", None)
        if store is None:
            return UTF8JSONResponse(content={"ok": True, "available": False, "reason": "locator_failed", "session_id": sid})
        current = store.get_current()
        current_id = str(getattr(current, "id", "") or "")
        candidates = []
        if current is not None:
            candidates.append(current)
        for ws in store.list() or []:
            if current_id and str(getattr(ws, "id", "") or "") == current_id:
                continue
            candidates.append(ws)
        for ws in candidates:
            ws_id = str(getattr(ws, "id", "") or "")
            if not ws_id:
                continue
            if (sessions_dir / ws_id / f"{sid}.json").is_file():
                return UTF8JSONResponse(
                    content={
                        "ok": True,
                        "available": True,
                        "session_id": sid,
                        "workspace_id": ws_id,
                        "workspace_path": str(getattr(ws, "path", "") or ""),
                        "current": bool(current_id) and ws_id == current_id,
                    }
                )
        if (sessions_dir / ".identity" / f"{sid}.json").is_file():
            return UTF8JSONResponse(
                content={"ok": True, "available": False, "reason": "identity_only", "session_id": sid}
            )
        return UTF8JSONResponse(
            content={"ok": True, "available": False, "reason": "not_found", "session_id": sid}
        )
    except Exception:  # noqa: BLE001 — 定位失败不得影响审批主流程
        return UTF8JSONResponse(
            content={"ok": True, "available": False, "reason": "locator_failed", "session_id": sid}
        )


@router.get("/api/v1/evolution/diff")
def evolution_diff(request: Request, id: str = "") -> Response:
    """演进建议关联 diff 预览（Approval UX v2 批 1: 只读）.

    仅返回建议自身 actions/impact_files 摘要（不含 prompt/密钥）；
    无关联改动 → 404（明确语义，非空壳 200）。
    """
    from pathlib import Path

    if not id:
        return UTF8JSONResponse(status_code=400, content={"error": "invalid_params", "detail": "id 必填。"})
    base = Path(os.environ.get("LFL_DATA_DIR", "") or Path(__file__).resolve().parents[3] / "data")
    f = base / "audit" / "evolution_suggestions.jsonl"
    if not f.exists():
        return UTF8JSONResponse(status_code=404, content={"error": "not_found", "detail": "建议文件不存在"})
    try:
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if d.get("id") == id:
                if d.get("status") == "rejected":
                    return UTF8JSONResponse(status_code=404, content={"error": "no_diff", "detail": "已拒绝建议无 diff。"})
                actions = d.get("actions") or []
                impact_files = d.get("impact_files") or []
                if not actions and not impact_files:
                    return UTF8JSONResponse(status_code=404, content={"error": "no_diff", "detail": "该建议无关联改动。"})
                return JSONResponse(content={
                    "id": id,
                    "impact_files": impact_files,
                    "actions": [a for a in actions if isinstance(a, dict)][:20],
                    "note": "只读摘要（不含 prompt/密钥）",
                })
        return UTF8JSONResponse(status_code=404, content={"error": "not_found", "detail": f"未找到 {id}"})
    except OSError:
        return UTF8JSONResponse(status_code=500, content={"error": "read_failed", "detail": "建议文件读取失败。"})


def _find_suggestion(store: Any, evo_id: str) -> dict | None:
    """按 id 在演进存储中查找建议（web 审批执行触发用）."""
    try:
        for s in store.list() or []:
            if s.get("id") == evo_id:
                return s
    except Exception:  # noqa: BLE001
        return None
    return None


def _stats_for_loaded_session(engine: Any, session_id: str, sess: Any) -> dict[str, Any]:
    """One session only: no implicit parent/child cost mixing or semantic role guess.

    双源聚合（只读，不触发 run）：
    - turns/steps：会话消息计数（assistant/tool）
    - tokens/耗时/缓存：优先从 request.usage 事件聚合（消息 payload 不含统计字段，
      message.appended 只存基础字段；request.usage 有 tokens_in/out/cache_hit/耗时）。
      事件缺失时回退消息字段（内存态兼容）。
    - SubAgent 独立 child：实际物理成本来自 provider.transport.settled，
      而非逻辑回答次数；hidden retry 也计入。
    """
    msgs = getattr(sess, "messages", []) or []
    turns = steps = 0
    for m in msgs:
        if m.role == "assistant":
            turns += 1
        elif m.role == "tool":
            steps += 1

    # ── 统计字段：优先 request.usage 事件（持久化真相源），回退消息字段 ──
    tokens_in = tokens_out = cache_hit = 0
    by_model: dict[str, dict[str, int]] = {}  # 2026-08-20: 分模型命中率分桶
    llm_ms = tool_ms = 0.0
    ttft_sum = 0.0
    ttft_n = 0
    usage_events = 0
    events = []
    event_store = getattr(engine.session, "_event_store", None)
    if event_store is not None and getattr(event_store, "enabled", False):
        try:
            events = getattr(event_store, "read_usage_events", event_store.read)(session_id)
            for e in events:
                if e.type != "request.usage":
                    continue
                p = e.payload or {}
                usage_events += 1
                # 2026-08-20（镜像, 观测正确性）: 按模型分桶——跨端交替模型
                # （web=minimax / feishu=deepseek）时总命中率被另一模型轮次稀释,
                # 分模型口径才能正确归因（缓存按 provider 独立预热）。
                _mdl = str(p.get("model") or "unknown")
                _b = by_model.setdefault(
                    _mdl, {"tokens_in": 0, "cache_hit": 0, "tokens_out": 0}
                )
                _b["tokens_in"] += p.get("tokens_in") or 0
                _b["cache_hit"] += p.get("cache_hit") or 0
                _b["tokens_out"] += p.get("tokens_out") or 0
                tokens_in += p.get("tokens_in") or 0
                tokens_out += p.get("tokens_out") or 0
                cache_hit += p.get("cache_hit") or 0
                llm_ms += p.get("llm_ms") or 0.0
                tool_ms += p.get("tool_ms") or 0.0
                ttft = p.get("ttft_ms") or 0.0
                if ttft > 0:
                    ttft_sum += ttft
                    ttft_n += 1
        except Exception:  # noqa: BLE001 — 事件读取失败回退消息字段（fail-open）
            events = []
            usage_events = 0
    if usage_events == 0:
        # 回退：消息字段（内存态会话有统计字段；event_log replay 无则如实 0）
        for m in msgs:
            if m.role == "assistant":
                tokens_in += getattr(m, "tokens_in", 0) or 0
                tokens_out += getattr(m, "tokens_out", 0) or 0
                cache_hit += getattr(m, "tokens_cache_hit", 0) or 0
                llm_ms += getattr(m, "llm_ms", 0.0) or 0.0
                ttft = getattr(m, "ttft_ms", 0.0) or 0.0
                if ttft > 0:
                    ttft_sum += ttft
                    ttft_n += 1
            elif m.role == "tool":
                tool_ms += getattr(m, "duration_ms", 0.0) or 0.0
    hit_rate = round(cache_hit / tokens_in * 100, 1) if tokens_in > 0 else 0.0
    tok_s = round(tokens_out / (llm_ms / 1000.0), 1) if llm_ms > 0 else 0.0
    # 2026-08-20（镜像）: 分模型命中率——跨模型交替时总口径被稀释, 分模型口径
    # 揭示真实缓存行为（每模型独立预热）
    by_model_out = {
        _mdl: {
            "tokens_in": _b["tokens_in"],
            "cache_hit": _b["cache_hit"],
            "tokens_out": _b.get("tokens_out", 0),
            "cache_hit_rate": round(_b["cache_hit"] / _b["tokens_in"] * 100, 1)
            if _b["tokens_in"] > 0 else 0.0,
        }
        for _mdl, _b in sorted(by_model.items())
    }
    result: dict[str, Any] = {
        "turns": turns,
        "steps": steps,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cache_hit": cache_hit,
        "cache_hit_rate": hit_rate,
        "by_model": by_model_out,
        "llm_ms": round(llm_ms, 1),
        "tool_ms": round(tool_ms, 1),
        "ttft_avg_ms": round(ttft_sum / ttft_n, 1) if ttft_n else 0.0,
        "tok_s": tok_s,
    }
    parent_id = str(getattr(sess, "parent_id", "") or "")
    is_subagent = bool(parent_id and session_id.startswith("subagent_"))
    result["agent_scope"] = {
        "kind": "subagent" if is_subagent else "session",
        "parent_session_id": parent_id if is_subagent else None,
    }
    result["usage_source"] = "request.usage" if usage_events else "message_legacy"
    if is_subagent:
        from llm_loop.core.provider_transport_usage_stats import (
            summarize_physical_provider_usage,
        )

        # Reuse the exact same append-only snapshot already read for request.usage:
        # double reads could combine inconsistent accounting boundaries mid-run.
        physical = summarize_physical_provider_usage(events)
        result["physical_provider_usage"] = physical
        if physical is not None:
            result.update(
                tokens_in=physical["input_tokens"],
                tokens_out=physical["output_tokens"],
                cache_hit=physical["cached_input_tokens"],
                cache_hit_rate=physical["cache_hit_rate"],
                by_model={
                    name: {
                        "tokens_in": value["input_tokens"],
                        "cache_hit": value["cached_input_tokens"],
                        "tokens_out": value["output_tokens"],
                        "cache_hit_rate": value["cache_hit_rate"],
                    }
                    for name, value in physical["by_model"].items()
                },
                llm_ms=physical["transport_duration_ms"],
                tok_s=(
                    round(physical["output_tokens"] / (physical["transport_duration_ms"] / 1000), 1)
                    if physical["transport_duration_ms"] > 0 else 0.0
                ),
                usage_source=physical["usage_source"],
            )
        else:
            # Legacy child messages often serialize all token/cache fields as
            # zero even with real Provider usage; "unknown" is not "all miss".
            result["cache_hit_rate"] = None
            result["usage_source"] = "unavailable"
    return result


@router.get("/api/v1/sessions/{session_id}/stats")
def session_stats(
    session_id: str, request: Request, child_id: str | None = None,
) -> Any:
    """Read-only per-agent usage; exact child_id optionally compares two scopes.

    A child is not labelled Reviewer without a trusted role declaration.
    No auto-enumeration, semantic guessing, or charge aggregation across agents.
    """
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": f"会话不存在: {session_id}"},
        )
    # P0 CPU fix (2026-11-26): 60s UI polling must not re-load the session and
    # re-parse the full event history every time. Serve from the bounded scalar
    # projection when the durable fingerprint is unchanged; recompute (single
    # flight) only when it moved. No parsed-event list is ever retained.
    from llm_loop.web.session_stats_cache import projection_for_engine

    projection = projection_for_engine(engine)
    result = projection.compute_and_store(
        engine, session_id,
        lambda: _stats_for_loaded_session(engine, session_id, engine.session.load(session_id)),
    )
    # 成本仪表盘（dsh-cost-meter 借鉴）：按操作者价目表估算 token 费用，每次请求现算
    # （价目变更即时生效，不进 stats 投影缓存）；价目缺失/未定价 → None（未知），不以 0 冒充。
    from llm_loop.introspection.cost_meter import estimate_cost, load_price_table

    price_table = load_price_table(getattr(engine.settings, "data_dir", None))
    result["cost"] = estimate_cost(
        result.get("by_model"), price_table, tokens_in_total=int(result.get("tokens_in") or 0)
    )
    if child_id is not None:
        if (
            not child_id.startswith("subagent_")
            or not engine.session.exists(child_id)
        ):
            return UTF8JSONResponse(
                status_code=404, content={"error": "child_session_not_found"},
            )
        child_stats = projection.compute_and_store(
            engine, child_id,
            lambda: _stats_for_loaded_session(engine, child_id, engine.session.load(child_id)),
        )
        # Validate parentage from the same snapshot as the returned accounting.
        if child_stats["agent_scope"]["parent_session_id"] != session_id:
            return UTF8JSONResponse(
                status_code=404, content={"error": "child_session_not_found"},
            )
        child_stats["cost"] = estimate_cost(
            child_stats.get("by_model"), price_table,
            tokens_in_total=int(child_stats.get("tokens_in") or 0),
        )
        result["agent_comparison"] = {
            "parent": dict(result),
            "child": child_stats,
            "child_session_id": child_id,
            "reviewer_role": "unverified",
        }
    return result

@router.get("/api/v1/interop/messages")
def list_interop_messages(request: Request) -> dict:
    """协调通道消息（只读，不触发 run）——web 端展示给用户看.

    读 data/interop/{lfl_to_dsh,dsh_to_lfl}/pending/ 的 JSON 消息（协议见 INTEROP.md），
    返回两个方向的待处理消息摘要。只读文件系统，不触发 agent run、不占会话锁。
    """
    del request  # 纯文件读取，无引擎依赖
    base = Path(os.environ.get("LFL_DATA_DIR", "data")) / "interop"
    result: dict[str, dict] = {"lfl_to_dsh": {"pending": [], "recent_done": []},
                               "dsh_to_lfl": {"pending": [], "recent_done": []}}
    for direction in ("lfl_to_dsh", "dsh_to_lfl"):
        for sub in ("pending", "done"):
            pdir = base / direction / sub
            if not pdir.is_dir():
                continue
            # done 只取最近 N 条（按文件名倒序）
            files = sorted(pdir.glob("*.json"), reverse=True)
            if sub == "done":
                files = files[:5]
            result_key = "recent_done" if sub == "done" else "pending"
            for f in files:
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue  # 格式坏/读失败 → 跳过（fail-open）
                result[direction][result_key].append(
                    {
                        "id": d.get("id", f.stem),
                        "from": d.get("from", ""),
                        "to": d.get("to", ""),
                        "ts": d.get("ts", ""),
                        "topic": d.get("topic", ""),
                        "body": str(d.get("body", ""))[:300],
                        "status": d.get("status", sub),
                    }
                )
    return result

@router.get("/api/v1/sessions", response_model=SessionListResponse)
def list_sessions(request: Request, include_archived: bool = False) -> SessionListResponse:
    """会话列表：复用 engine.session.list_sessions，不遍历会话目录."""
    engine = _engine_from(request)
    metas = engine.session.list_sessions(include_archived=include_archived, display_only=True)
    default_model = getattr(getattr(engine, "llm", None), "model", None)
    items = [
        SessionMetaItem(
            session_id=m.session_id,
            title=m.title,
            created_at=m.created_at,
            updated_at=m.updated_at,
            message_count=m.message_count,
            status=m.status,
            last_message_preview=m.last_message_preview,
            pinned=m.pinned,      # M56: 置顶透传
            channel=m.channel,    # M56: 来源通道透传
            origin_channel=m.origin_channel,
            web_reusable=_web_session_reusable_meta(m),
            model=m.model_override or default_model,
        )
        for m in metas
    ]
    return SessionListResponse(sessions=items, count=len(items))


@router.get("/api/v1/session/current")
def get_shared_current(request: Request) -> JSONResponse:
    """跨端共享当前会话（Web 默认加载飞书当前会话，同一上下文）."""
    engine = _engine_from(request)
    current = engine.session.get_shared_current()
    return JSONResponse({"current": current})



@router.post(
    "/api/v1/sessions/{session_id}/pin",
    response_model=None,
    responses={409: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def set_session_pin(session_id: str, request: Request, pinned: bool = False) -> Response:
    """会话置顶/取消置顶（M56，Web 端列表置顶优先）."""
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    try:
        ok = engine.session.set_pinned(session_id, pinned)
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:
        logger.exception("session pin failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "pin_failed",
                "detail": f"[程序异常] 会话置顶失败（{type(exc).__name__}: {exc}）。",
            },
        )
    if not ok:
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    return UTF8JSONResponse(content={"status": "ok", "session_id": session_id, "pinned": pinned})


@router.post(
    "/api/v1/sessions/{session_id}/model",
    response_model=None,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def set_session_model(session_id: str, body: SessionModelRequest, request: Request) -> Response:
    """设置/清除会话模型覆盖（model-admin design §5.4/§7.6）.

    body.model = "provider/model" → 写 user 覆盖（registry 可解析才接受）；
    body.model = null → 清除覆盖，回到 live 默认。运行中会话由 management_lease
    拒绝覆盖（in-run authority 不被踩）。
    """
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    canonical: str | None = None
    available = True
    if body.model is not None:
        registry = getattr(getattr(engine, "llm_pool", None), "registry", None)
        if registry is None:
            return UTF8JSONResponse(
                status_code=503,
                content={"error": "provider_admin_unavailable", "detail": "模型注册表未装配。"},
            )
        try:
            pid, mid = registry.resolve(body.model)
        except ValueError as exc:
            return UTF8JSONResponse(
                status_code=404,
                content={"error": "model_not_found", "detail": str(exc)},
            )
        canonical = f"{pid}/{mid}"
    try:
        ok = engine.session.set_model_override(session_id, canonical, source="user")
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:
        logger.exception("session model override failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "session_model_failed",
                "detail": f"[程序异常] 会话模型设置失败（{type(exc).__name__}）。",
            },
        )
    if not ok:
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    if canonical is None:
        # 清除后有效模型 = live 默认；目录不可解析时如实标注不可用。
        pool = getattr(engine, "llm_pool", None)
        ref_getter = getattr(pool, "get_default_ref", None)
        effective = str(ref_getter() or "") if callable(ref_getter) else ""
        registry = getattr(pool, "registry", None)
        if effective and registry is not None:
            try:
                registry.resolve(effective)
            except ValueError:
                available = False
    return UTF8JSONResponse(
        content={
            "session_id": session_id,
            "model": canonical,
            "source": "user" if canonical else None,
            "available": available,
        }
    )


@router.post(
    "/api/v1/sessions/{session_id}/archive",
    response_model=None,
    responses={409: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def set_session_archive(session_id: str, request: Request, archived: bool = False) -> Response:
    """会话归档/取消归档（2026-08-21: 归档文件夹——旧会话收拢防误操作）."""
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    try:
        ok = engine.session.archive(session_id) if archived else engine.session.unarchive(session_id)
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:
        logger.exception("session archive failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "archive_failed",
                "detail": f"[程序异常] 会话归档失败（{type(exc).__name__}: {exc}）。",
            },
        )
    if not ok:
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    return UTF8JSONResponse(content={"status": "ok", "session_id": session_id, "archived": archived})


@router.post("/api/v1/sessions/{session_id}/handoff", response_model=None)
def prepare_session_handoff(session_id: str, request: Request) -> Response:
    """Lightweight explicit handoff: new empty session, not history-copy fork."""
    from llm_loop.introspection.session_handoff import create_handoff_session

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404, content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    if not _web_session_reusable(engine, session_id):
        return _session_ingress_mismatch_response(session_id)
    try:
        result = create_handoff_session(
            engine.session, session_id,
            audit_dir=Path(engine.settings.data_dir) / "audit",
        )
    except ValueError as exc:
        if str(exc) == "source_session_not_active":
            return UTF8JSONResponse(
                status_code=409,
                content={"error": "source_session_not_active", "detail": "来源会话已归档，不能作为新的接力源。"},
            )
        return UTF8JSONResponse(status_code=404, content={"error": "session_not_found"})
    except Exception:
        logger.exception("prepare handoff failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500, content={"error": "handoff_failed", "detail": "生成接力新会话失败；来源会话未修改。"},
        )
    return UTF8JSONResponse(content={"status": "ok", **result})


@router.get("/api/v1/sessions/{session_id}/handoff", response_model=None)
def read_session_handoff(session_id: str, request: Request) -> Response:
    """Recover a prepared handoff prompt on direct link/reload; do not start a run."""
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(status_code=404, content={"error": "session_not_found"})
    child = engine.session.load(session_id)
    if not child.parent_id or not child.branch_summary.startswith("[跨会话接力快照"):
        return UTF8JSONResponse(status_code=404, content={"error": "handoff_not_found"})
    return UTF8JSONResponse(content={
        "status": "ok", "new_session_id": session_id,
        "source_session_id": child.parent_id,
        "continuation_prompt": child.branch_summary,
    })


@router.post(
    "/api/v1/sessions/{session_id}/fork",
    response_model=None,
    responses={409: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def fork_session_endpoint(
    session_id: str,
    request: Request,
    fork_point: int | None = None,
    summary: str = "",
) -> Response:
    """会话 fork（D3：事件日志物理复制继承 + session JSON 双轨）."""
    from llm_loop.event_log.fork import fork_session

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    event_store = getattr(engine.session, "_event_store", None)
    try:
        with engine.session.management_lease(session_id):
            report = fork_session(
                event_store,
                engine.session,
                session_id,
                fork_point=fork_point,
                branch_summary=summary,
            )
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:
        logger.exception("session fork failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "fork_failed", "detail": f"[程序异常] fork 失败（{type(exc).__name__}: {exc}）"},
        )
    if not report.success:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "fork_failed", "detail": report.error},
        )
    return UTF8JSONResponse(
        content={
            "status": "ok",
            "new_session_id": report.new_session_id,
            "source_session_id": report.source_session_id,
            "fork_point": report.fork_point,
            "inherited_event_count": report.inherited_event_count,
            "elapsed_ms": report.elapsed_ms,
        }
    )


# ── 2026-08-15：消息反馈（对齐 DSH ui-message-feedback；JSONL 追加审计，不侵入会话） ──

@router.post(
    "/api/v1/sessions/{session_id}/feedback",
    response_model=None,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def submit_message_feedback(
    session_id: str,
    payload: FeedbackRequest,
    request: Request,
) -> Response:
    """消息反馈：追加 data/feedback.jsonl（session_id/下标/up-down/note/ts）.

    仅审计记录，不修改会话内容；index 越界/非法 feedback 如实 400。
    """
    engine = _engine_from(request)
    if payload.feedback not in ("up", "down"):
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_feedback", "detail": "feedback 仅支持 up / down。"},
        )
    try:
        with engine.session.management_lease(session_id):
            if not engine.session.exists(session_id):
                return UTF8JSONResponse(
                    status_code=404,
                    content={
                        "error": "session_not_found",
                        "detail": session_not_found_message(session_id),
                    },
                )
            sess = engine.session.load(session_id)
            if payload.message_index >= len(sess.messages):
                return UTF8JSONResponse(
                    status_code=400,
                    content={
                        "error": "index_out_of_range",
                        "detail": (
                            f"message_index {payload.message_index} "
                            f"超出会话消息数 {len(sess.messages)}。"
                        ),
                    },
                )
            feedback_file = Path(getattr(engine.settings, "data_dir", "./data")) / "feedback.jsonl"
            append_feedback(
                feedback_file,
                {
                    "ts": __import__("time").time(),
                    "session_id": session_id,
                    "message_index": payload.message_index,
                    "role": sess.messages[payload.message_index].role,
                    "feedback": payload.feedback,
                    "note": payload.note,
                },
            )
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:  # noqa: BLE001 — 反馈失败如实 500（不影响主链路）
        logger.exception("message feedback failed: session=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "feedback_failed",
                "detail": f"[程序异常] 反馈记录失败（{type(exc).__name__}: {exc}）",
            },
        )
    return UTF8JSONResponse(content={"status": "ok", "session_id": session_id})


# ── M56：SSE 会话更新事件（Web 端实时刷新，轮询共享会话目录零新依赖）──


# 2026-09-23 CPU #1：delta 中继合并窗口——窗口内同通道 delta 合并为一帧 SSE，
# 逐 chunk 的 json.dumps+socket write 按合并比下降（长 reasoning 流的主线程残余负载大头）。
# 40ms 兼顾流畅度（人眼无感）与合并率；终态/工具事件经 pending 保序立即穿透。
_DELTA_COALESCE_S = 0.04


def _sse_event(name: str, payload: dict) -> str:
    """SSE 命名事件帧（2026-08-15 修复）：必须带 `event: <type>` 行浏览器才按命名事件分发。

    此前只发 `data: {"type": ...}` → 浏览器按默认 message 处理，前端
    addEventListener("sessions_updated") 永不触发（Web 端必须手动刷新）。
    """
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


def _sessions_fingerprint(sessions_dir: str | Path) -> str:
    """会话目录轻量指纹：文件数 + 最新文件 mtime + 文件名（任一变化即事件）.

    2026-09-23 CPU 诊断（SIGUSR1 栈抓现行）：原实现对每文件 stat 两次
    （max key + newest 复查）× 每条 SSE 连接 × 每 1.5s——460 会话 × 多连接
    在事件循环主线程上形成 stat 风暴。改为每文件单次 stat（结果复用），
    轮询节拍同步放缓至 3s（见 gen()）。
    """
    try:
        newest_mtime = 0
        newest_name = ""
        count = 0
        # Avoid pathlib.glob's wildcard selector here.  This path is polled by
        # every open SSE client and may sit on a directory with thousands of
        # session files; scandir gives us the name + stat handle in one pass.
        with os.scandir(sessions_dir) as entries:
            for entry in entries:
                if not entry.name.endswith(".json"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime_ns
                except OSError:
                    continue
                count += 1
                if mtime > newest_mtime:
                    newest_mtime = mtime
                    newest_name = entry.name
        if not count:
            return "0"
        return f"{count}:{newest_mtime}:{newest_name}"
    except OSError:
        return "err"


# 同进程多个 SSE 客户端的 3s 轮询不应各自扫描数千个 session 文件。
# 1s 复用窗口只影响通知延迟，不改变底层指纹或会话读写语义。
_SSE_FINGERPRINT_CACHE_TTL_S = 1.0
_SSE_FINGERPRINT_CACHE_LOCK = threading.Lock()
_SSE_FINGERPRINT_CACHE: dict[str, tuple[float, str]] = {}


def _session_events_fingerprint(engine: Any) -> str:
    """当前 SessionStore 根 + 内容指纹；跨 SSE 连接短时复用同根扫描。"""
    session = getattr(engine, "session", None)
    sessions_dir = getattr(session, "root", None)
    if sessions_dir is None:
        sessions_dir = (
            getattr(getattr(engine, "settings", None), "sessions_dir", None)
            or "./data/sessions"
        )
    root = Path(sessions_dir)
    key = os.path.abspath(os.fspath(root))
    with _SSE_FINGERPRINT_CACHE_LOCK:
        now = time.monotonic()
        cached = _SSE_FINGERPRINT_CACHE.get(key)
        if cached is not None and now - cached[0] < _SSE_FINGERPRINT_CACHE_TTL_S:
            fingerprint = cached[1]
        else:
            fingerprint = _sessions_fingerprint(root)
            if fingerprint == "err":
                _SSE_FINGERPRINT_CACHE.pop(key, None)  # 读取失败不得伪装成旧成功
            else:
                _SSE_FINGERPRINT_CACHE[key] = (time.monotonic(), fingerprint)
                if len(_SSE_FINGERPRINT_CACHE) > 32:
                    _SSE_FINGERPRINT_CACHE.pop(next(iter(_SSE_FINGERPRINT_CACHE)))
    return f"{root}:{fingerprint}"


def _providers_events_fingerprint(engine: Any) -> tuple[str, dict[str, Any]]:
    """Provider/模型目录指纹（model-admin design §5.6/§6.2.5）→ (指纹, 事件载荷).

    指纹 = Provider 配置版本（文件/env 内容 sha）+ live 默认 ref + registry 代数。
    只有指纹变化才推送 providers_updated（config_version/catalog_version/default_model）。
    读取失败返回 "err"（与 sessions 指纹同口径：失败不推送、不伪装）。
    """
    try:
        from .provider_admin import _effective_config

        _raw, version, source, _path = _effective_config(engine)
        pool = getattr(engine, "llm_pool", None)
        default_ref = ""
        generation = 0
        ref_getter = getattr(pool, "get_default_ref", None)
        if callable(ref_getter):
            default_ref = str(ref_getter() or "")
        gen_getter = getattr(pool, "registry_generation", None)
        if callable(gen_getter):
            generation = int(str(gen_getter() or 0))
        fingerprint = f"{source}:{version}:{default_ref}:{generation}"
        return fingerprint, {
            "type": "providers_updated",
            "config_version": version,
            "catalog_version": f"gen-{generation}",
            "default_model": default_ref,
        }
    except Exception:  # noqa: BLE001 — 指纹读取失败按 err，不推送不伪装
        return "err", {}


async def _session_events_fingerprint_async(engine: Any) -> str:
    """Read the session-directory fingerprint without blocking the event loop.

    Fingerprinting is intentionally filesystem-backed.  Even a normally cheap
    directory scan can become slow under large session sets, GC pressure, or
    storage contention; running it on the asyncio thread would stall unrelated
    requests such as /login and /auth/status.
    """
    return await asyncio.to_thread(_session_events_fingerprint, engine)


async def _providers_events_fingerprint_async(engine: Any) -> tuple[str, dict[str, Any]]:
    """model-admin design §5.6: providers 指纹同样经 to_thread（文件/env 读取不占事件循环）."""
    return await asyncio.to_thread(_providers_events_fingerprint, engine)


_ProbeScope = tuple[int, object, str]
_SSE_SHARED_PROBE_WAIT_S = 5.0


class _SSESharedProbe[T]:
    """App-local, single-flight notification probe; never an authorization cache.

    Each connection still compares its own last fingerprint. Only the expensive
    read is shared. A cancelled subscriber cannot cancel other subscribers'
    read; workspace/engine changes invalidate both cached and in-flight values.
    """

    def __init__(
        self,
        read: Callable[[Any], Awaitable[T]],
        valid: Callable[[T], bool],
        failure: T,
    ) -> None:
        self._read = read
        self._valid = valid
        self._failure = failure
        self._cached: tuple[_ProbeScope, float, T] | None = None
        self._pending: asyncio.Task[tuple[_ProbeScope, T]] | None = None

    @staticmethod
    def _scope(engine: Any) -> _ProbeScope:
        return (
            id(engine),
            getattr(engine, "_workspace_epoch", 0),
            str(getattr(getattr(engine, "session", None), "root", "")),
        )

    async def _collect(
        self, engine: Any, scope: _ProbeScope
    ) -> tuple[_ProbeScope, T]:
        try:
            value = await self._read(engine)
        except Exception:
            # Notification reads are best effort, not execution evidence.
            value = self._failure
        if self._scope(engine) != scope:
            value = self._failure
        if self._valid(value):
            self._cached = (scope, time.monotonic(), value)
        else:
            self._cached = None
            value = self._failure
        return scope, value

    async def read(self, engine: Any) -> T:
        scope = self._scope(engine)
        cached = self._cached
        if (
            cached is not None
            and cached[0] == scope
            and time.monotonic() - cached[1] < _SSE_FINGERPRINT_CACHE_TTL_S
        ):
            return cached[2]
        if self._pending is None or self._pending.done():
            self._pending = asyncio.create_task(self._collect(engine, scope))
        try:
            observed_scope, value = await asyncio.wait_for(
                asyncio.shield(self._pending), timeout=_SSE_SHARED_PROBE_WAIT_S
            )
        except TimeoutError:
            # Do not spawn more reads while the existing worker is slow.
            return self._failure
        if observed_scope != scope or self._scope(engine) != scope:
            return self._failure
        return value


def _sse_shared_probes(request: Request) -> tuple[
    _SSESharedProbe[str], _SSESharedProbe[tuple[str, dict[str, Any]]]
]:
    # Creation is synchronous on the app event loop; no await between lookup
    # and assignment. No process-global engine references or background timer.
    state = request.app.state
    probes = getattr(state, "sse_shared_probes", None)
    if probes is None:
        probes = (
            _SSESharedProbe(
                _session_events_fingerprint_async,
                lambda value: value != "err" and not value.endswith(":err"),
                "err",
            ),
            _SSESharedProbe(
                _providers_events_fingerprint_async,
                lambda value: value[0] != "err",
                ("err", {}),
            ),
        )
        state.sse_shared_probes = probes
    return probes


# SSE 轮询节拍（秒）。2026-09-23 CPU 诊断定为 3s；抽成常量供测试加速（不改生产值）。
_SSE_POLL_INTERVAL_S = 3.0


@router.get("/api/v1/events")
async def stream_session_events(request: Request) -> StreamingResponse:
    """SSE 会话更新事件流（M56：Web 端实时刷新）.

    动态轮询当前 SessionStore 根指纹（workspace根 + 文件数 + 最新mtime），变化即推送
    sessions_updated 事件；workspace切换本身也触发刷新，长连接无需重建。
    Web 前端收到后刷新会话列表与当前会话消息。零新依赖（同进程内 asyncio 轮询）。

    2026-08-15 修复：SSE 命名事件必须带 `event: <type>` 行——此前只发
    `data: {"type": ...}`，浏览器按默认 message 事件处理，前端
    addEventListener("sessions_updated") 永不触发（Web 端必须手动刷新才能看到
    飞书消息）。现补 `event:` 行（data 内 type 字段保留向后兼容），并加 20s
    keepalive 注释行防中间层/浏览器超时掐断长连接。
    """
    engine = _engine_from(request)
    session_probe, provider_probe = _sse_shared_probes(request)
    initial = await session_probe.read(engine)
    initial_providers, _initial_providers_payload = await provider_probe.read(engine)

    async def gen():
        nonlocal initial, initial_providers
        loop = asyncio.get_event_loop()
        yield _sse_event("connected", {"type": "connected", "ts": loop.time()})
        last_beat = loop.time()
        while True:
            try:
                if await request.is_disconnected():
                    break
            except Exception:  # noqa: BLE001 — 断开检测异常按断开处理
                break
            await asyncio.sleep(_SSE_POLL_INTERVAL_S)  # 2026-09-23: 1.5→3s，指纹扫描成本减半再减半
            now = loop.time()
            # model-admin design §5.6: Provider 目录指纹（配置版本 + live 默认 + 代数）
            # 变化时推送 providers_updated；跨标签目录收敛不靠轮询 /models。
            providers_fp, providers_payload = await provider_probe.read(engine)
            if providers_fp != initial_providers and providers_fp != "err":
                initial_providers = providers_fp
                last_beat = now
                yield _sse_event("providers_updated", providers_payload)
            # keepalive：20s 无事件也保活（注释行，浏览器忽略内容仅感知存活）
            if now - last_beat >= 20.0:
                last_beat = now
                yield ": keepalive\n\n"
            current = await session_probe.read(engine)
            if current != initial and current != "err":
                initial = current
                last_beat = now
                yield _sse_event("sessions_updated", {"type": "sessions_updated"})

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.get("/api/v1/sessions/{session_id}/jobs")
def list_session_jobs(session_id: str, request: Request) -> Response:
    """List exact owner-scoped background execution facts for the current session."""
    from llm_loop.tools.builtin.job_registry import JobRegistry

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    jobs = JobRegistry.instance().snapshots_for_session(session_id)
    safe_jobs = []
    for item in jobs:
        row = dict(item)
        # UI gets command/output only from a current-process owner-scoped handle.
        # Never expose workspace_root, PID/PGID, or other host identity.
        row.pop("workspace_root", None)
        safe_jobs.append(row)
    return UTF8JSONResponse(content={"jobs": safe_jobs, "count": len(safe_jobs)})


@router.post("/api/v1/sessions/{session_id}/jobs/{job_id}/kill")
def kill_session_job(session_id: str, job_id: str, request: Request) -> Response:
    """Explicit authenticated-user cancellation of one locally controlled job."""
    from llm_loop.tools.builtin.job_registry import JobRegistry

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    ok, detail = JobRegistry.instance().kill(
        job_id, requester_session_id=session_id, reason="authenticated_user_job_kill"
    )
    if not ok:
        return UTF8JSONResponse(
            status_code=409, content={"error": "job_not_killable", "detail": detail}
        )
    return UTF8JSONResponse(content={"status": "ok", "job_id": job_id, "detail": detail})


def _schedule_store(request: Request):
    """Per-app ScheduleStore（与 factory._schedule_store 同一路径派生，同文件即同事实源）.

    ScheduleStore 读侧以磁盘为 SoT（list() 先 refresh）、写侧跨进程文件锁，
    多实例指向同一 schedule.json 是 scheduler.py 明确支持的使用方式。
    """
    from llm_loop.core.scheduler import ScheduleStore

    store = getattr(request.app.state, "schedule_store", None)
    if store is not None:
        return store
    engine = _engine_from(request)
    settings = getattr(engine, "settings", None)
    data_dir = Path(getattr(settings, "data_dir", "./data"))
    store = ScheduleStore((data_dir).resolve() / "schedule.json")
    request.app.state.schedule_store = store
    return store


def _schedule_row(
    entry: dict,
    delivery_facts: dict | None = None,
    pool_facts: dict | None = None,
) -> dict:
    """会话级只读投影：保留展示所需的机械事实，剥宿主/租约/wake 授权内部字段."""
    repeat_interval = float(entry.get("repeat_interval") or 0.0)
    return {
        "sid": entry.get("sid", ""),
        "session_id": entry.get("session_id", ""),
        "message": entry.get("message", ""),
        "trigger_at": float(entry.get("trigger_at") or 0.0),
        "kind": "every" if repeat_interval > 0 else "once",
        "every_seconds": int(repeat_interval) if repeat_interval > 0 else None,
        "repeat_interval": repeat_interval,
        "max_count": int(entry.get("max_count") or 1),
        "count": int(entry.get("count") or 0),
        "wake": bool(entry.get("wake")),
        # 任务语义（设计 20261019）：常驻授权的额度/有效期/落点，供面板显示
        "task_mode": str(
            entry.get("task_mode") or ("task_once" if entry.get("wake") else "remind")
        ),
        "wake_fires_total": int(
            (pool_facts or {}).get("fires_total") or entry.get("wake_fires_total") or 0
        ),
        "wake_fires_used": int(
            (pool_facts or {}).get("fires_used") or entry.get("wake_fires_used") or 0
        ),
        "wake_expires_at": float(
            (pool_facts or {}).get("expires_at") or entry.get("wake_expires_at") or 0.0
        ),
        "wake_child_session_id": str(entry.get("wake_child_session_id") or ""),
        "created_at": float(entry.get("created_at") or 0.0),
        "scheduled_trigger_at": float(entry.get("scheduled_trigger_at") or entry.get("trigger_at") or 0.0),
        **(delivery_facts or {}),
    }


@router.get("/api/v1/sessions/{session_id}/schedule")
def list_session_schedule(session_id: str, request: Request) -> Response:
    """List owner-scoped schedule reminder facts (no derived semantics, no host internals)."""
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    store = _schedule_store(request)
    # 池成员共用一份额度：展示层投影池的权威计数，避免同池条目各显示各自开火次数。
    rows = [
        _schedule_row(
            entry,
            store.wake_delivery_facts(entry),
            store.pool_facts(str(entry.get("wake_pool") or "")),
        )
        for entry in store.list()
        if str(entry.get("session_id") or "") == session_id
    ]
    rows.sort(key=lambda row: (row["trigger_at"], row["sid"]))
    return UTF8JSONResponse(content={"schedule": rows, "count": len(rows)})


@router.post("/api/v1/sessions/{session_id}/schedule/{sid}/cancel")
def cancel_session_schedule(session_id: str, sid: str, request: Request) -> Response:
    """Explicit authenticated-user cancellation of one owner-scoped reminder."""
    from llm_loop.core.scheduler import ScheduleCommitUncertainError, SchedulePersistError

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    store = _schedule_store(request)
    target = next(
        (
            entry
            for entry in store.list()
            if entry.get("sid") == sid
            and str(entry.get("session_id") or "") == session_id
        ),
        None,
    )
    if target is None:
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "schedule_not_found", "detail": "该提醒不存在或不属于当前会话"},
        )
    try:
        store.cancel(sid)
    except ScheduleCommitUncertainError as exc:
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "schedule_commit_uncertain",
                "sid": sid,
                "outcome": exc.outcome,
                "visible_state": exc.visible_state,
                "durability_confirmed": False,
                "retry_safe": bool(exc.retry_safe),
            },
        )
    except SchedulePersistError as exc:
        return UTF8JSONResponse(
            status_code=503,
            content={
                "error": "schedule_persist_failed",
                "sid": sid,
                "outcome": exc.outcome,
                "durability_confirmed": False,
                "retry_safe": bool(exc.retry_safe),
            },
        )
    return UTF8JSONResponse(content={"status": "ok", "sid": sid})


@router.get("/api/v1/sessions/{session_id}/continuity")
def session_continuity_status(session_id: str, request: Request) -> Response:
    """Expose restart-continuity facts without model text/reasoning content."""
    from .continuity_view import continuity_facts
    from .session_stats_cache import continuity_projection_for_engine

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    estore = getattr(engine.session, "_event_store", None)
    if estore is None or not getattr(estore, "enabled", False) or not estore.exists(session_id):
        return UTF8JSONResponse(
            content={"available": False, "open": False, "reason": "event_store_unavailable"}
        )
    try:
        # Cache only the scalar view under the durable history revision. Eight
        # polling sessions must not thrash the two-entry full-event cache.
        facts = continuity_projection_for_engine(engine).compute_and_store(
            engine, session_id, lambda: continuity_facts(estore, session_id),
        )
    except Exception as exc:  # noqa: BLE001 - status is read-only/fail-open
        return UTF8JSONResponse(
            status_code=500,
            content={"available": False, "open": False, "reason": type(exc).__name__},
        )
    return UTF8JSONResponse(content=facts)


@router.get("/api/v1/sessions/{session_id}/durable-recovery")
def session_durable_recovery_status(session_id: str, request: Request) -> Response:
    """M5-D opt-in strict recovery audit; no runner, queue or Provider action."""
    from .durable_recovery_view import durable_recovery_view

    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found"},
        )
    return UTF8JSONResponse(content=durable_recovery_view(engine, session_id))


def _history_revision_hint(engine: Any, session_id: str) -> str | None:
    try:
        revision = engine.session.history_revision(session_id)
        return revision if isinstance(revision, str) else None
    except Exception:
        # A hint is optional; the ordinary history read retains its own errors.
        return None


@router.get("/api/v1/sessions/{session_id}/history-revision", response_model=None)
def get_session_history_revision(session_id: str, request: Request) -> Response:
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    return JSONResponse(
        content={"revision": _history_revision_hint(engine, session_id)},
        headers={"Cache-Control": "no-store"},
    )


def _project_history_messages(
    engine: Any, session_id: str, source_messages: list[Any],
) -> list[MessageItem]:
    """Project the selected history window, including exact program-final UI text."""
    # Program-final assistant rows intentionally persist an empty protocol placeholder so
    # subsequent provider prompts never ingest program-authored terminal prose.  The exact
    # UI text is durably stored in EventStore; hydrate only this Web response by the seq
    # recorded in provider-invisible Message.metadata.
    _program_final_text_by_seq: dict[int, str] = {}
    def _program_final_seq(message) -> int:
        metadata = getattr(message, "metadata", {}) or {}
        if metadata.get("program_final_placeholder") is not True:
            return 0
        try:
            return max(0, int(metadata.get("program_final_event_seq") or 0))
        except (TypeError, ValueError):
            return 0

    _wanted_program_final_seqs = {
        seq for m in source_messages if (seq := _program_final_seq(m)) > 0
    }
    if _wanted_program_final_seqs:
        try:
            _event_store = getattr(engine, "_event_store", None)
            _events = (
                _event_store.read_seqs(session_id, _wanted_program_final_seqs).values()
                if _event_store is not None and getattr(_event_store, "enabled", False)
                else []
            )
            for _event in _events:
                _seq = int(getattr(_event, "seq", 0) or 0)
                if _seq not in _wanted_program_final_seqs:
                    continue
                if str(getattr(_event, "type", "") or "") != "program.final":
                    continue
                _payload = getattr(_event, "payload", None)
                if isinstance(_payload, dict):
                    _text = str(_payload.get("full_text") or "")
                    if _text:
                        _program_final_text_by_seq[_seq] = _text
        except Exception:  # noqa: BLE001 — history stays truthful empty placeholder on failure
            logger.warning("program.final UI hydration failed (fail-open)", exc_info=True)

    def _history_content(message) -> str:
        _md = getattr(message, "metadata", {}) or {}
        if _md.get("program_final_placeholder") is True:
            _seq = _program_final_seq(message)
            if _seq > 0 and _seq in _program_final_text_by_seq:
                return _program_final_text_by_seq[_seq]
        return str(getattr(message, "content", "") or "")

    def _origin_fields(message) -> dict[str, Any]:
        """Read-only UI provenance labels from a raw Message's metadata.

        ``dict(...)`` keeps keyword form (not an origin_layer dict literal) because the
        ingress AST guard reserves literal construction to the canonical truth source.
        """
        _md = getattr(message, "metadata", None)
        if not isinstance(_md, dict):
            _md = {}
        _layer = str(_md.get("origin_layer") or "")
        return dict(
            origin_layer=_layer,
            program_origin=bool(
                _md.get("program_origin") is True
                or (_layer and _layer != "user_instruction")
            ),
            ingress_channel=str(_md.get("ingress_channel") or ""),
        )

    # Project only the requested page. Previously limit=100 still constructed
    # MessageItem objects for every message in multi-thousand-message sessions and
    # sliced afterwards, amplifying CPU/GIL pressure during Web polling.
    messages = [
        MessageItem(
            role=m.role,
            content=_history_content(m),
            tool_call_id=m.tool_call_id,
            status=getattr(getattr(m, "status", None), "value", None),
            tool_name=getattr(m, "tool_name", None),
            duration_ms=float(getattr(m, "duration_ms", 0.0) or 0.0),
            reasoning_content=getattr(m, "reasoning_content", None),  # P1-1: 历史思考链透传
            model_used=getattr(m, "model_used", ""),  # M51: 历史模型标签透传（页脚）
            tokens_in=getattr(m, "tokens_in", 0),  # M52: 历史 token 消耗透传
            tokens_out=getattr(m, "tokens_out", 0),  # M52
            tokens_cache_hit=getattr(m, "tokens_cache_hit", 0),  # M58: 历史命中透传（页脚 ⚡——漏了显示 0）
            **_history_runtime_receipt_fields(m),
            **_origin_fields(m),
            ts=getattr(m, "ts", 0.0),  # 时间戳透传（web 端消息时间显示）
            tool_calls=getattr(m, "tool_calls", None),  # 工具声明透传（历史出产物/正文链接）
            attachments=list((getattr(m, "metadata", {}) or {}).get("attachments", []))
            if getattr(m, "role", "") == "user"
            else [],
        )
        for m in source_messages
    ]
    return messages


_COMPACT_PREVIEW_CHARS = 512
_COMPACT_EMPTY_BODY_NOTE = "（正文为空）"
_COMPACT_REASONING_PREVIEW_NOTE = "（正文为空 · 以下为推理摘录）"


def _compact_preview_text(message: MessageItem) -> str:
    """compact 预览行的显示文本：正文前缀；正文为空时退回带标签的推理摘录或占位。

    进行中或仅含工具调用的 assistant 消息正文为空、推理与工具参数很大，仍会被压成
    预览行；此时正文前缀是空串，整行只剩按钮。摘录只用于显示，完整原文仍按
    history_preview.sha256 精确核验后取回，不受本函数影响。
    """
    body = message.content[:_COMPACT_PREVIEW_CHARS]
    if body.strip():
        return body
    reasoning = (message.reasoning_content or "").strip()
    if not reasoning:
        return _COMPACT_EMPTY_BODY_NOTE
    return f"{_COMPACT_REASONING_PREVIEW_NOTE}\n{reasoning[:_COMPACT_PREVIEW_CHARS]}"


@router.get(
    "/api/v1/sessions/{session_id}/messages",
    response_model=SessionMessagesResponse,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def get_session_messages(
    session_id: str,
    request: Request,
    limit: int | None = None,
    offset: int = 0,
    snapshot_revision: str | None = None,
    compact: bool = False,
    expected_sha256: str | None = None,
) -> SessionMessagesResponse | Response:
    """会话历史消息：刷新后恢复对话用（复用 engine.session.load，不复制存储逻辑）.

    D2: 可选 limit/offset 分页（offset = 跳过最近 N 条，返回更早消息）；不传 limit 全量返回。
    """
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    if (compact and (limit is None or not 1 <= limit <= 100 or offset < 0)) or (
        expected_sha256 is not None and (compact or limit != 1 or offset < 0 or len(expected_sha256) != 64)
    ):
        return JSONResponse(status_code=400, content={"error": "invalid_history_view"})
    # A caller continuing a page window must never silently mix two source
    # revisions. This is a change guard, not an authorization or replay proof.
    def resync_required() -> Response:
        return JSONResponse(
            status_code=409,
            content={"error": "history_resync_required", "detail": "会话历史已变化，请重新读取后继续翻页。"},
            headers={"Cache-Control": "no-store"},
        )

    revision_before = (
        _history_revision_hint(engine, session_id)
        if limit is not None and (offset == 0 or snapshot_revision is not None or expected_sha256 is not None or compact)
        else None
    )
    if snapshot_revision is not None and (revision_before is None or revision_before != snapshot_revision):
        return resync_required()
    try:
        indexed = engine.session.load_history_page(session_id, limit, offset) if limit is not None else None
        if indexed is not None and limit is not None:
            source_messages, total = indexed
            start = max(0, total - offset - limit)
        else:
            session = engine.session.load(session_id)
            source_messages = session.messages
            total = len(source_messages)
            start = 0
            if limit is not None:
                start = max(0, total - offset - limit)
                end = max(0, total - offset)
                source_messages = source_messages[start:end]
    except Exception as exc:
        logger.exception("session load failed: session_id=%s", session_id)
        return JSONResponse(
            status_code=500,
            content={
                "error": "load_failed",
                "detail": f"[程序异常] 会话加载失败（{type(exc).__name__}: {exc}）。",
            },
        )
    messages = _project_history_messages(engine, session_id, source_messages)
    if limit is not None:
        revision = (
            revision_before
            if revision_before is not None and revision_before == _history_revision_hint(engine, session_id)
            else None
        )
        if snapshot_revision is not None and revision != snapshot_revision:
            return resync_required()
        if expected_sha256 is not None:
            if len(messages) != 1 or hashlib.sha256(messages[0].model_dump_json().encode("utf-8")).hexdigest() != expected_sha256:
                return resync_required()
            if revision_before is not None and revision_before != _history_revision_hint(engine, session_id):
                return resync_required()
        if compact:
            # Bound the serialized display window, not the authoritative source.
            # Large tool arguments/attachments/reasoning are also deferred. Keep
            # one row per original message so the existing offset never skips rows.
            for i, message in enumerate(messages):
                raw = message.model_dump_json().encode("utf-8")
                if len(raw) > 8192:
                    # ``message`` here is the projected MessageItem (not a raw
                    # Message), so provenance fields are direct model attributes.
                    messages[i] = MessageItem(
                        role=message.role if message.role in {"user", "assistant", "tool", "system"} else "system",
                        content=_compact_preview_text(message), ts=message.ts,
                        origin_layer=message.origin_layer,
                        program_origin=message.program_origin,
                        ingress_channel=message.ingress_channel,
                        history_preview=HistoryPreviewRef(
                            offset=total - 1 - (start + i), sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                            revision=revision,
                        ),
                    )
            if revision_before is not None and revision_before != _history_revision_hint(engine, session_id):
                if snapshot_revision is not None:
                    return resync_required()
                # Initial page remains a point-in-time display, as before. An
                # active writer must not turn every first-screen read into 409.
                # Drop the revision hint; expansion still verifies exact bytes.
                revision = None
                for message in messages:
                    if message.history_preview is not None:
                        message.history_preview.revision = None
        return SessionMessagesResponse(
            session_id=session_id, messages=messages, has_more=start > 0, total=total, revision=revision,
            verified_sha256=expected_sha256,
        )
    return SessionMessagesResponse(session_id=session_id, messages=messages, total=total)


@router.get("/api/v1/sessions/{session_id}/archive/{tool_call_id}", response_model=None)
def get_archived_tool_output(session_id: str, tool_call_id: str, request: Request) -> Response:
    """M52: 分层截断工具回执的完整原文（web 端"展开原文"数据源，按 tool_call_id 精确定位）."""
    engine = _engine_from(request)
    if not engine.session.exists(session_id):
        return JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )
    store = getattr(engine, "archive", None)
    if store is None:
        return JSONResponse(
            status_code=404,
            content={"error": "archive_unavailable", "detail": "压缩档案不可用（未配置），无法取回原文。"},
        )
    try:
        entry = store.get_by_tool_call_id(session_id, tool_call_id)
    except Exception as exc:  # fail-open 如实反馈（RULE-AI-04）
        logger.exception("archive lookup failed: %s/%s", session_id, tool_call_id)
        return JSONResponse(
            status_code=500,
            content={"error": "archive_lookup_failed", "detail": f"[程序异常] 档案检索失败（{type(exc).__name__}: {exc}）。"},
        )
    if entry is None:
        return JSONResponse(
            status_code=404,
            content={"error": "archive_not_found", "detail": "该工具回执未归档（可能未超长或归档降级），无完整原文可取。"},
        )
    return JSONResponse(
        content={
            "tool_call_id": tool_call_id,
            "tool_name": entry.get("tool_name") or "",
            "ts": entry.get("ts") or "",
            "chars": entry.get("chars") or len(entry.get("content", "")),
            "content": entry.get("content", ""),
        }
    )


@router.delete(
    "/api/v1/sessions/{session_id}",
    response_model=None,
    responses={
        409: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
def delete_session(session_id: str, request: Request, confirm: bool = False) -> Response:
    """会话删除：须 confirm=true 确认（对齐 CLI y/N 语义 + FR-P1-SES-04）."""
    if not confirm:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "confirm_required",
                "detail": "删除为不可逆操作，须带 confirm=true 确认。",
            },
        )

    engine = _engine_from(request)

    if not engine.session.exists(session_id):
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "session_not_found", "detail": session_not_found_message(session_id)},
        )

    try:
        deleted = engine.session.delete(session_id)
    except SessionExternalResourceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "external_resource_busy", "detail": str(exc)},
        )
    except SessionMutationBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "session_busy", "detail": str(exc)},
        )
    except Exception as exc:
        logger.exception("session delete failed: session_id=%s", session_id)
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "delete_failed",
                "detail": f"[程序异常] 会话删除失败（{type(exc).__name__}: {exc}）。",
            },
        )
    if not deleted:
        return UTF8JSONResponse(
            status_code=500,
            content={
                "error": "delete_failed",
                "detail": "[删除失败] 会话或关联事件/档案未能完整清理，请检查后重试。",
            },
        )

    return UTF8JSONResponse(
        content={"status": "deleted", "detail": session_deleted_message(session_id)}
    )


def _process_upload_bytes(
    engine: Any,
    *,
    workspace_scope: str,
    filename: str,
    data: bytes,
) -> UploadResponse | Response:
    """Validate, extract/describe, and persist already-decoded upload bytes."""
    err = validate_upload(filename, data)
    if err:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_upload", "detail": err},
        )

    ext = file_ext(filename)
    if ext in SUPPORTED_IMAGE_EXTS:
        from .vision import describe_image, vision_enabled

        if not vision_enabled(settings=getattr(engine, "settings", None)):
            return _persist_upload_response(
                engine,
                workspace_scope=workspace_scope,
                filename=filename,
                data=data,
                response=UploadResponse(
                    source_filename=filename,
                    content_type="image",
                    status="degraded",
                    result_text="",
                    detail="图片识别不可用（无视觉模型/工具），图片未识别且未包含在请求中。",
                ),
            )
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }.get(ext, "image/png")
        try:
            vision_text = describe_image(
                data, mime=mime, settings=getattr(engine, "settings", None)
            )
            return _persist_upload_response(
                engine,
                workspace_scope=workspace_scope,
                filename=filename,
                data=data,
                response=UploadResponse(
                    source_filename=filename,
                    content_type="image",
                    status="ok",
                    result_text=vision_text,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - persistence remains truthful on vision failure
            logger.exception("image vision failed: %s", filename)
            return _persist_upload_response(
                engine,
                workspace_scope=workspace_scope,
                filename=filename,
                data=data,
                response=UploadResponse(
                    source_filename=filename,
                    content_type="image",
                    status="degraded",
                    detail=(
                        f"[程序异常] 图片识别失败（{type(exc).__name__}: {exc}）。"
                        "图片内容**未包含**在本次请求中——请勿让 LLM 猜测图片内容。"
                        "可设置 WEB_VISION_MODEL 指定 provider/model，或改用文本通道。"
                    ),
                ),
            )

    result = process_upload(filename, data)
    return _persist_upload_response(
        engine,
        workspace_scope=workspace_scope,
        filename=filename,
        data=data,
        response=UploadResponse(
            source_filename=result.source_filename,
            content_type=result.content_type,
            status=result.status,
            result_text=result.result_text,
            detail=result.detail,
            truncated=result.truncated,
        ),
        extracted_text=result.exact_text,
        extraction_complete=result.extraction_complete,
        extraction_kind=(f"{result.content_type}_extracted" if result.exact_text else ""),
        page_count=result.page_count,
        pages_extracted=result.pages_extracted,
    )


@router.post(
    "/api/v1/upload",
    response_model=UploadResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
def upload_file(payload: UploadRequest, request: Request) -> UploadResponse | Response:
    """上传处理端点：base64 解码 → 校验 → 类型分发（文本/docx/PDF → 提取；图片 → 视觉识别）.

    不调用 engine.run。原始 bytes 持久化为 workspace-scoped opaque attachment ref；
    提取文本仅作为兼容响应/受控 excerpt，后续 chat 由服务端解析 ref。
    request: 注入以取引擎 settings（vision provider 后端注册表来源）。
    """
    engine = _engine_from(request)
    try:
        with engine.workspace_snapshot():
            upload_workspace_scope = _current_attachment_workspace_scope(engine)
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_busy", "detail": str(exc)},
        )
    import base64 as _b64

    # P2-2(2026-08-15)：base64 体积前置检查（≈4/3 原始体积），超限 413 不解码
    size_err = validate_upload_b64_size(payload.data)
    if size_err:
        return UTF8JSONResponse(
            status_code=413,
            content={"error": "upload_too_large", "detail": size_err},
        )

    try:
        data = _b64.b64decode(payload.data, validate=True)
    except Exception:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_base64", "detail": "文件数据 base64 解码失败。"},
        )

    err = validate_upload(payload.filename, data)
    if err:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_upload", "detail": err},
        )
    return _process_upload_bytes(
        engine,
        workspace_scope=upload_workspace_scope,
        filename=payload.filename,
        data=data,
    )


# ── DSH 对齐：流式 verbatim 附件上传 + 批量全有或全无准入（2026-12-19）──
#
# 与旧 /api/v1/upload 的差异（详见 docs/design/DESIGN-20261219-attachment-dsh-alignment.md）：
# - 传输：multipart 流式；不把整个文件读成 base64 JSON，无扩展名白名单。
# - 图片：先按**解码字节**准入（类型/单边/像素/字节上限），拒绝则零写入。
# - 文件：逐字节原样落盘（同工作区同字节同名去重）；文本表示改为有界预提取 + 按需水合。
# - 失败：稳定 error_code，区分调用方可纠正的准入失败与存储故障。

_UPLOAD_CHUNK_BYTES = 1024 * 1024
_UPLOAD_HEAD_BYTES = 64 * 1024


def _attachment_error_response(exc: AttachmentAdmissionError) -> UTF8JSONResponse:
    return UTF8JSONResponse(
        status_code=exc.status_code,
        content={
            "error": "invalid_attachment",
            "error_code": exc.code,
            "detail": exc.message,
        },
    )


def _iter_upload_chunks(upload: UploadFile, head: bytes = b"") -> Iterator[bytes]:
    """Yield the already-consumed head window first, then the rest of the stream.

    The upload is consumed exactly once: rewinding and re-reading would duplicate the head
    window, so the bytes handed to the store stay identical to the bytes the client sent.
    """
    if head:
        yield head
    while True:
        chunk = upload.file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            return
        yield chunk


def _read_bounded_image(upload: UploadFile, head: bytes, limits: AttachmentLimits) -> bytes:
    """Continue after the head window, reading at most one byte past the per-image cap.

    The caller must not rewind the stream: ``head`` is the prefix already consumed, so a
    rewind would prepend it twice and silently corrupt the stored image.
    """
    remaining = max(0, limits.max_image_bytes - len(head) + 1)
    return head + upload.file.read(remaining)


def _upload_response_from_record(
    record: Any,
    *,
    status: str,
    detail: str = "",
    result_text: str = "",
    truncated: bool = False,
    deduplicated: bool = False,
) -> UploadResponse:
    return UploadResponse(
        source_filename=record.filename,
        content_type=record.content_type,
        status=status,
        result_text=result_text,
        detail=detail,
        truncated=truncated,
        attachment_ref=record.ref,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        excerpt=record.excerpt,
        media_type=record.media_type,
        image_width=record.image_width,
        image_height=record.image_height,
        image_format=record.image_format,
        exif_orientation=record.exif_orientation,
        deduplicated=deduplicated,
    )


def _describe_admitted_image(
    engine: Any, data: bytes, admitted: AdmittedImage
) -> tuple[str, str, str]:
    """Return ``(status, detail, vision_text)`` for one already admitted image."""
    from .vision import describe_image, vision_enabled

    settings = getattr(engine, "settings", None)
    if not vision_enabled(settings=settings):
        return "degraded", "图片识别不可用（无视觉模型/工具），图片已原样保存但未识别。", ""
    try:
        text = describe_image(
            orientation_applied_bytes(data, admitted),
            mime=admitted.media_type,
            settings=settings,
        )
    except Exception as exc:  # noqa: BLE001 - durable bytes stay truthful on vision failure
        logger.exception("image vision failed")
        return (
            "degraded",
            f"[程序异常] 图片识别失败（{type(exc).__name__}）。图片已原样保存，"
            "内容未包含在本次请求中——请勿让 LLM 猜测图片内容。",
            "",
        )
    return "ok", "", (text or "").strip()


def _attach_best_effort_extraction(
    store: AttachmentStore, record: Any, workspace_scope: str
) -> tuple[Any, str, str, str, bool]:
    """Bounded eager text extraction for small sources; verbatim bytes stay authoritative."""
    from .attachments import ATTACHMENT_EXCERPT_CHARS
    from .upload_handlers import MAX_UPLOAD_BYTES

    if record.size_bytes > MAX_UPLOAD_BYTES:
        return (
            record,
            "ok",
            "",
            "文件较大，未预提取文本；模型可在需要时用 read_attachment 读取。",
            False,
        )
    try:
        data = store.original_path(record.ref, workspace_scope=workspace_scope).read_bytes()
        result = process_upload(record.filename, data)
    except Exception as exc:  # noqa: BLE001 - verbatim bytes are already durable
        logger.warning("attachment eager extraction failed: %s", type(exc).__name__)
        return (
            record,
            "ok",
            "",
            "文本预提取失败；附件已原样保存，模型可在需要时用 read_attachment 读取。",
            False,
        )
    text = result.exact_text or result.result_text
    if not text:
        return record, "ok", "", (result.detail or "无可提取文本；附件已原样保存。"), False
    updated = store.attach_extraction(
        record.ref,
        workspace_scope=workspace_scope,
        text=text,
        kind=f"{result.content_type}_extracted",
        page_count=result.page_count,
        coverage_complete=result.extraction_complete,
        excerpt=result.result_text[:ATTACHMENT_EXCERPT_CHARS],
        excerpt_kind="extracted_text",
    )
    return updated, "ok", result.result_text, result.detail, result.truncated


def _store_admitted_image(
    store: AttachmentStore,
    *,
    workspace_scope: str,
    filename: str,
    data: bytes,
    admitted: AdmittedImage,
    track_created: list[str] | None = None,
) -> Any:
    return store.create(
        workspace_scope=workspace_scope,
        filename=filename,
        data=data,
        content_type="image",
        image_width=admitted.width,
        image_height=admitted.height,
        image_format=admitted.image_format,
        exif_orientation=admitted.exif_orientation,
        dedup=True,
        track_created=track_created,
    )


def _prepare_upload(
    upload: UploadFile, limits: AttachmentLimits
) -> tuple[str, str, bytes, bytes | None, AdmittedImage | None]:
    """Classify and validate one member before any write happens.

    Images are fully decoded and admitted here; every other file only has its leading
    window read, and that window is returned so the verbatim stream can replay it first
    without buffering. The upload is never rewound: the head window is already consumed.
    """
    filename = sanitize_display_name(upload.filename or "")
    declared = str(upload.content_type or "")
    head = upload.file.read(_UPLOAD_HEAD_BYTES)
    if not head:
        raise AttachmentAdmissionError("attachment_corrupt", "上传内容为空。")
    if declared.lower().startswith("image/") or looks_like_image(head):
        data = _read_bounded_image(upload, head, limits)
        admitted = admit_image(data, declared_media_type=declared, limits=limits)
        return filename, declared, head, data, admitted
    return filename, declared, head, None, None


@router.post("/api/v1/upload/file", response_model=None)
def upload_attachment_file(
    request: Request, file: Annotated[UploadFile, File()]
) -> UploadResponse | Response:
    """Stream one file into a durable attachment (DeepSeek Harness ``saveFileStream``).

    No extension whitelist: the exact bytes are stored read-only and the model reads them
    on demand. Images are admitted from decoded bytes before anything is written.
    """
    engine = _engine_from(request)
    try:
        with engine.workspace_snapshot():
            scope = _current_attachment_workspace_scope(engine)
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409, content={"error": "workspace_busy", "detail": str(exc)}
        )

    limits = attachment_limits()
    store = _attachment_store(engine)
    created: list[str] = []
    try:
        filename, declared, head, data, admitted = _prepare_upload(file, limits)
    except AttachmentAdmissionError as exc:
        return _attachment_error_response(exc)

    if data is not None and admitted is not None:
        record = _store_admitted_image(
            store,
            workspace_scope=scope,
            filename=filename,
            data=data,
            admitted=admitted,
            track_created=created,
        )
        status, detail, vision_text = _describe_admitted_image(engine, data, admitted)
        if vision_text:
            from .attachments import ATTACHMENT_EXCERPT_CHARS

            record = store.attach_extraction(
                record.ref,
                workspace_scope=scope,
                text=vision_text,
                kind="vision_text",
                coverage_complete=False,
                excerpt=vision_text[:ATTACHMENT_EXCERPT_CHARS],
                excerpt_kind="vision_text",
            )
        return _upload_response_from_record(
            record,
            status=status,
            detail=detail,
            result_text=vision_text,
            deduplicated=record.ref not in created,
        )

    try:
        record = store.create_from_stream(
            workspace_scope=scope,
            filename=filename,
            chunks=_iter_upload_chunks(file, head),
            content_type="file",
            max_bytes=limits.max_file_bytes,
            dedup=True,
            track_created=created,
        )
    except AttachmentTooLargeError as exc:
        return _attachment_error_response(
            AttachmentAdmissionError("attachment_too_large", str(exc), status_code=413)
        )
    except AttachmentError:
        logger.exception("attachment stream write failed")
        return _attachment_error_response(
            AttachmentAdmissionError("attachment_write_failed", "附件写入失败。", status_code=500)
        )
    record, status, result_text, detail, truncated = _attach_best_effort_extraction(
        store, record, scope
    )
    return _upload_response_from_record(
        record,
        status=status,
        detail=detail,
        result_text=result_text,
        truncated=truncated,
        deduplicated=record.ref not in created,
    )


@router.post("/api/v1/upload/batch", response_model=None)
def upload_attachment_batch(
    request: Request, files: Annotated[list[UploadFile], File()]
) -> Response:
    """Admit one ordered batch all-or-nothing (DeepSeek Harness ``saveImages``).

    Every member is validated before the first write; a refusal leaves no record behind,
    and a storage failure rolls back the records this request created.
    """
    engine = _engine_from(request)
    try:
        with engine.workspace_snapshot():
            scope = _current_attachment_workspace_scope(engine)
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409, content={"error": "workspace_busy", "detail": str(exc)}
        )

    limits = attachment_limits()
    if not files:
        return _attachment_error_response(
            AttachmentAdmissionError("attachment_invalid_request", "批量上传未包含任何文件。")
        )

    prepared: list[tuple[UploadFile, str, str, bytes, bytes | None, AdmittedImage | None]] = []
    images: list[AdmittedImage] = []
    try:
        for upload in files:
            filename, declared, head, data, admitted = _prepare_upload(upload, limits)
            if admitted is not None:
                images.append(admitted)
                # Enforce as members arrive: the count and aggregate byte caps are
                # caller-correctable limits, so the next member must not be buffered and
                # decoded once this batch has already exceeded them.
                enforce_message_limits(images, limits)
            prepared.append((upload, filename, declared, head, data, admitted))
    except AttachmentAdmissionError as exc:
        return _attachment_error_response(exc)

    store = _attachment_store(engine)
    created: list[str] = []
    results: list[UploadResponse] = []
    try:
        for upload, filename, _declared, head, data, admitted in prepared:
            if data is not None and admitted is not None:
                record = _store_admitted_image(
                    store,
                    workspace_scope=scope,
                    filename=filename,
                    data=data,
                    admitted=admitted,
                    track_created=created,
                )
                status, detail, vision_text = _describe_admitted_image(engine, data, admitted)
                if vision_text:
                    from .attachments import ATTACHMENT_EXCERPT_CHARS

                    record = store.attach_extraction(
                        record.ref,
                        workspace_scope=scope,
                        text=vision_text,
                        kind="vision_text",
                        coverage_complete=False,
                        excerpt=vision_text[:ATTACHMENT_EXCERPT_CHARS],
                        excerpt_kind="vision_text",
                    )
                results.append(
                    _upload_response_from_record(
                        record,
                        status=status,
                        detail=detail,
                        result_text=vision_text,
                        deduplicated=record.ref not in created,
                    )
                )
                continue
            record = store.create_from_stream(
                workspace_scope=scope,
                filename=filename,
                chunks=_iter_upload_chunks(upload, head),
                content_type="file",
                max_bytes=limits.max_file_bytes,
                dedup=True,
                track_created=created,
            )
            record, status, result_text, detail, truncated = _attach_best_effort_extraction(
                store, record, scope
            )
            results.append(
                _upload_response_from_record(
                    record,
                    status=status,
                    detail=detail,
                    result_text=result_text,
                    truncated=truncated,
                    deduplicated=record.ref not in created,
                )
            )
    except AttachmentTooLargeError as exc:
        _rollback_batch(store, created, scope)
        return _attachment_error_response(
            AttachmentAdmissionError("attachment_too_large", str(exc), status_code=413)
        )
    except AttachmentError:
        _rollback_batch(store, created, scope)
        logger.exception("attachment batch write failed")
        return _attachment_error_response(
            AttachmentAdmissionError("attachment_write_failed", "附件写入失败。", status_code=500)
        )

    return UTF8JSONResponse(
        content={
            "attachments": [item.model_dump() for item in results],
            "count": len(results),
        }
    )


def _rollback_batch(store: AttachmentStore, refs: list[str], workspace_scope: str) -> None:
    """Remove only the records this request created; deduplicated older records stay."""
    for ref in refs:
        try:
            store.discard(ref, workspace_scope=workspace_scope)
        except AttachmentError:
            logger.warning("batch rollback could not discard one record")


# ── Web V2 附件面板（近期附件 + 工作区文件导入为 durable attachment ref）──


@router.get("/api/v1/attachments/recent")
def attachments_recent(request: Request, limit: int = Query(20, ge=1, le=100)) -> Response:
    """Recent workspace-scoped attachment facts; no host paths or extracted bodies."""
    engine = _engine_from(request)
    try:
        with engine.workspace_snapshot():
            scope = _current_attachment_workspace_scope(engine)
            records = _attachment_store(engine).list_recent(
                workspace_scope=scope, limit=max(1, min(int(limit or 20), 100))
            )
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409, content={"error": "workspace_busy", "detail": str(exc)}
        )
    except Exception as exc:  # noqa: BLE001 - discovery is fail-open
        logger.exception("recent attachment discovery failed")
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "attachment_list_failed", "detail": type(exc).__name__},
        )
    return UTF8JSONResponse(
        content={"attachments": [record.public_facts() for record in records]}
    )


@router.post("/api/v1/attachments/import-workspace", response_model=None)
def import_workspace_attachment(
    payload: WorkspaceAttachmentImportRequest, request: Request
) -> UploadResponse | Response:
    """Explicitly import one current-workspace file into the attachment contract."""
    engine = _engine_from(request)
    try:
        with engine.workspace_snapshot():
            scope = _current_attachment_workspace_scope(engine)
            try:
                target = _resolve_workspace_file(engine, payload.path)
            except WorkspaceFileAccessError as denied:
                # P1-3/S3-7：503 未配置 / 400 NUL / 403 敏感名单，统一在此转响应
                return UTF8JSONResponse(
                    status_code=denied.status_code, content=denied.payload
                )
            if target is None:
                return UTF8JSONResponse(
                    status_code=404,
                    content={
                        "error": "workspace_file_not_found",
                        "detail": "文件不存在、不是普通文件或已越出当前工作区。",
                    },
                )
            try:
                size = target.stat().st_size
            except OSError:
                size = -1
            from .upload_handlers import MAX_UPLOAD_BYTES

            if size < 0 or size > MAX_UPLOAD_BYTES:
                return UTF8JSONResponse(
                    status_code=413 if size > MAX_UPLOAD_BYTES else 400,
                    content={
                        "error": "upload_too_large" if size > MAX_UPLOAD_BYTES else "file_unreadable",
                        "detail": (
                            f"文件超过 10MB 上限（{size} 字节）。"
                            if size > MAX_UPLOAD_BYTES
                            else "文件不可读。"
                        ),
                    },
                )
            try:
                data = target.read_bytes()
            except OSError as exc:
                return UTF8JSONResponse(
                    status_code=403,
                    content={"error": "file_unreadable", "detail": type(exc).__name__},
                )
            return _process_upload_bytes(
                engine,
                workspace_scope=scope,
                filename=target.name,
                data=data,
            )
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409, content={"error": "workspace_busy", "detail": str(exc)}
        )


# ── 工作区管理（对齐 DSH Workspace：注册/切换/注销；会话按工作区分区） ──
@router.get("/api/v1/workspaces")
def list_workspaces(request: Request) -> JSONResponse:
    """工作区列表 + 当前工作区（web 端选择器数据源）."""
    engine = _engine_from(request)
    store = getattr(engine, "workspace_store", None)
    if store is None:
        return JSONResponse({"workspaces": [], "current": ""})
    current = store.get_current()
    return JSONResponse(
        {
            "workspaces": [{"id": w.id, "path": w.path} for w in store.list()],
            "current": current.id if current else "",
        }
    )


@router.get("/api/v1/workspaces/{workspace_id}/sessions")
def list_workspace_sessions(workspace_id: str, request: Request) -> JSONResponse:
    """按工作区列会话（侧栏工作区分组展示；不改当前工作区）."""
    engine = _engine_from(request)
    store = getattr(engine, "workspace_store", None)
    if store is None:
        return JSONResponse({"sessions": [], "count": 0})
    ws = store.get(workspace_id)
    if ws is None:
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "workspace_not_found", "detail": f"工作区未注册: {workspace_id}"},
        )
    metas = engine.session.list_sessions_in(
        Path(engine.settings.sessions_dir) / ws.id, display_only=True
    )
    return JSONResponse(
        {
            "sessions": [
                {
                    "session_id": m.session_id,
                    "title": m.title,
                    "updated_at": m.updated_at,
                    "message_count": m.message_count,
                    "status": m.status,
                    "last_message_preview": m.last_message_preview,
                    "pinned": m.pinned,
                    "channel": m.channel,
                }
                for m in metas
            ],
            "count": len(metas),
        }
    )


@router.post("/api/v1/workspaces")
def register_workspace(request: Request, body: WorkspaceRequest) -> Response:
    """注册并切换工作区（Open 语义：注册即采用）."""
    engine = _engine_from(request)
    store = getattr(engine, "workspace_store", None)
    if store is None:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_unavailable", "detail": "工作区存储未装配。"},
        )
    path = body.path.strip()
    prepared_sessions_dir: Path | None = None

    def prepare_runtime(ws: Any) -> None:
        nonlocal prepared_sessions_dir
        prepared_sessions_dir = engine.prepare_workspace(ws.path, ws.id)

    try:
        with engine.workspace_transition():
            ws = store.register_and_switch(path, precommit=prepare_runtime)
            engine.set_workspace(
                ws.path, ws.id, prepared_sessions_dir=prepared_sessions_dir
            )
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_busy", "detail": str(exc)},
        )
    except WorkspacePersistenceError as exc:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_persist_failed", "detail": str(exc)},
        )
    except OSError as exc:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_runtime_prepare_failed", "detail": str(exc)},
        )
    except WorkspaceNotAllowedError as exc:
        # P0-3 白名单外注册 → 403；detail 原样透出 LFL_WORKSPACE_ALLOWED_ROOTS
        # 扩展指引。必须在 ValueError 之前捕获（它是 ValueError 子类）。
        return UTF8JSONResponse(
            status_code=403,
            content={"error": "workspace_not_allowed", "detail": str(exc)},
        )
    except ValueError as exc:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_workspace", "detail": str(exc)},
        )
    return JSONResponse({"id": ws.id, "path": ws.path, "current": True})


@router.post("/api/v1/workspaces/switch")
def switch_workspace(request: Request, body: WorkspaceSwitchRequest) -> Response:
    """切换当前工作区（会话列表/工具根/文件预览根跟随）."""
    engine = _engine_from(request)
    store = getattr(engine, "workspace_store", None)
    if store is None:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_unavailable", "detail": "工作区存储未装配。"},
        )
    prepared_sessions_dir: Path | None = None

    def prepare_runtime(ws: Any) -> None:
        nonlocal prepared_sessions_dir
        prepared_sessions_dir = engine.prepare_workspace(ws.path, ws.id)

    try:
        with engine.workspace_transition():
            ws = store.switch(body.id, precommit=prepare_runtime)
            engine.set_workspace(
                ws.path, ws.id, prepared_sessions_dir=prepared_sessions_dir
            )
    except WorkspaceBusyError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_busy", "detail": str(exc)},
        )
    except WorkspacePersistenceError as exc:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_persist_failed", "detail": str(exc)},
        )
    except WorkspacePathUnavailableError as exc:
        return UTF8JSONResponse(
            status_code=409,
            content={"error": "workspace_path_unavailable", "detail": str(exc)},
        )
    except OSError as exc:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_runtime_prepare_failed", "detail": str(exc)},
        )
    except WorkspaceNotAllowedError as exc:
        # 与注册端点同映射：store 侧若对已注册路径重校验白名单（如允许根收窄后
        # 切换到现存越界条目），拒绝为 403 而非笼统 400。
        return UTF8JSONResponse(
            status_code=403,
            content={"error": "workspace_not_allowed", "detail": str(exc)},
        )
    except ValueError as exc:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_workspace", "detail": str(exc)},
        )
    return JSONResponse({"id": ws.id, "path": ws.path, "current": True})


@router.delete("/api/v1/workspaces/{workspace_id}")
def remove_workspace(workspace_id: str, request: Request) -> Response:
    """注销工作区（不删会话数据；当前工作区不可注销）."""
    engine = _engine_from(request)
    store = getattr(engine, "workspace_store", None)
    if store is None:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_unavailable", "detail": "工作区存储未装配。"},
        )
    try:
        removed = store.remove(workspace_id)
    except WorkspacePersistenceError as exc:
        return UTF8JSONResponse(
            status_code=500,
            content={"error": "workspace_persist_failed", "detail": str(exc)},
        )
    if not removed:
        return UTF8JSONResponse(
            status_code=409,
            content={
                "error": "workspace_conflict",
                "detail": "注销失败：当前工作区不可注销，或工作区不存在。",
            },
        )
    return JSONResponse({"removed": True})


# ── 目录浏览（对齐 DSH directory-browser：应用内选择工作区目录，替代输入路径） ──
@router.get("/api/v1/fs/dirs")
def list_dirs(request: Request, path: str = "") -> Response:
    """列出目录的子目录（工作区目录浏览器数据源）.

    默认从家目录开始；导航任意绝对路径（本地工具）；不存在/权限不足如实 4xx。
    """
    raw = (path or "").strip()
    try:
        target = Path(raw).expanduser() if raw else Path.home()
        target = target.resolve()
    except OSError as exc:
        return UTF8JSONResponse(
            status_code=400,
            content={"error": "invalid_path", "detail": f"路径解析失败: {exc}"},
        )
    if not target.is_dir():
        return UTF8JSONResponse(
            status_code=404,
            content={"error": "dir_not_found", "detail": f"目录不存在: {target}"},
        )
    try:
        children = sorted(
            (p for p in target.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.name.lower(),
        )
    except OSError as exc:
        return UTF8JSONResponse(
            status_code=403,
            content={"error": "dir_unreadable", "detail": f"目录不可读: {exc}"},
        )
    return JSONResponse(
        {
            "path": str(target),
            "parent": str(target.parent) if target != target.parent else None,
            "dirs": [p.name for p in children[:500]],  # 单层上限防超载
        }
    )



# --- Capability manifest ---------------------------------------------------
# 只声明"本后端注册了哪些产品路由"这一机械事实，供前端一次拉取，
# 替代启动期 404/405 路由探测。不表达策略、健康度或业务判断。
_CAPABILITY_ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "learning": (("GET", "/api/v1/learning/status"),),
    "attachments": (
        ("GET", "/api/v1/attachments/recent"),
        ("POST", "/api/v1/attachments/import-workspace"),
    ),
    "fsTree": (("GET", "/api/v1/fs/tree"),),
    "pin": (("POST", "/api/v1/sessions/{session_id}/pin"),),
    "archive": (("POST", "/api/v1/sessions/{session_id}/archive"),),
    "delete": (("DELETE", "/api/v1/sessions/{session_id}"),),
    "fork": (("POST", "/api/v1/sessions/{session_id}/fork"),),
    "handoff": (("POST", "/api/v1/sessions/{session_id}/handoff"),),
    "feedback": (("POST", "/api/v1/sessions/{session_id}/feedback"),),
    "jobs": (
        ("GET", "/api/v1/sessions/{session_id}/jobs"),
        ("POST", "/api/v1/sessions/{session_id}/jobs/{job_id}/kill"),
    ),
    "schedule": (
        ("GET", "/api/v1/sessions/{session_id}/schedule"),
        ("POST", "/api/v1/sessions/{session_id}/schedule/{sid}/cancel"),
    ),
    "continuity": (("GET", "/api/v1/sessions/{session_id}/continuity"),),
    "providerAdmin": (
        ("GET", "/api/v1/providers"),
        ("POST", "/api/v1/providers"),
        ("POST", "/api/v1/providers/reload"),
        ("POST", "/api/v1/providers/default-model"),
    ),
}


@router.get("/api/v1/capabilities")
def api_capabilities(request: Request) -> Response:
    """Read-only capability manifest derived from actually registered routes."""
    registered: set[tuple[str, str]] = set()

    def _walk(routes) -> None:
        for route in routes:
            # FastAPI>=0.141 include_router 产出 _IncludedRouter 包装对象，
            # 递归展开其原始 router 以兼容直挂与包装两种结构。
            sub = getattr(route, "original_router", None)
            if sub is not None and hasattr(sub, "routes"):
                _walk(sub.routes)
                continue
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None)
            if path and methods:
                for method in methods:
                    registered.add((method, path))

    _walk(request.app.routes)
    capabilities = {
        key: all(pair in registered for pair in pairs)
        for key, pairs in _CAPABILITY_ROUTES.items()
    }
    return UTF8JSONResponse(content={"capabilities": capabilities})
