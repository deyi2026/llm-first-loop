"""Web 接入层（薄壳适配器，M36）。

复用 load_settings + build_engine（与 CLI 同源装配路径），核心零改动。
CLI / Web /（未来飞书）共用同一 LoopEngine 实例。
"""

import logging
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from llm_loop.config import load_env_file, load_settings
from llm_loop.factory import build_engine
from llm_loop.knowledge_score.runner import KnowledgeScoreLoop
from llm_loop.timekeeping import system_local_now

from .auth import (
    SESSION_COOKIE_NAME,
    HostGuardMiddleware,
    LoginRateLimiter,
    WebSessionStore,
    canonical_host,
    configured_origin_allowlist,
    is_loopback,
    normalize_origin,
    request_auth_required,
    request_authenticated,
    require_api_key,
    validate_auth_require,
    validate_binding,
    validate_origin_allowlist,
)
from .auth_routes import router as auth_router
from .routes import UTF8JSONResponse, router
from .task_budget_canary import load_operator_web_canary, restricted_session_id

logger = logging.getLogger(__name__)

__all__ = ["build_app", "main"]

_STATIC_DIR = Path(__file__).resolve().parent / "static"

_MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})


def _scope_header(scope, name: bytes) -> str:
    for key, value in scope.get("headers") or []:
        if key.lower() == name:
            return value.decode("latin-1", errors="replace").strip()
    return ""


def _mount_peer_routes(app: FastAPI, settings) -> None:
    """把 peer 受控端 HTTP 面挂进主 app（DESIGN-20261107 §D8 T5）。

    独立 mount 而不并入 ``router``：peer 请求只认四头 HMAC，不套浏览器侧
    ``require_api_key``（凭证混用）。缺 secret 时仍挂路由——每个请求会按
    ``peer_not_paired`` 拒绝，不会出现"无密钥但可访问"。

    D15（独立审查 P1-1，2026-11-08）：主 app 以明文 HTTP 暴露在非 loopback
    绑定上时拒绝挂载 peer 面——HMAC 不保护工件机密性，LAN 明文等于把
    fs.read 工件内容暴露给同网段。fail-closed：不挂载（peer 面不可用）
    而不是明文可用；显式逃生阀 ``PEER_ALLOW_PLAINTEXT_BIND=1`` 留给
    用户自担风险的隔离试验环境。
    """
    from llm_loop.web.auth import is_loopback

    bind_host = str(
        getattr(settings, "web_host", None)
        or getattr(settings, "peer_bind_host", "127.0.0.1")
    ).strip() or "127.0.0.1"
    allow_plaintext = bool(getattr(settings, "peer_allow_plaintext_bind", False))
    if not is_loopback(bind_host) and not allow_plaintext:
        import logging

        logging.getLogger(__name__).error(
            "peer 面拒绝挂载：WEB_HOST=%s 非 loopback 且无 TLS（D15 明文禁令）。"
            "LAN 部署请走 SSH 隧道 + loopback，或反向 TLS 终结后设置 "
            "PEER_ALLOW_PLAINTEXT_BIND=1 自担风险。", bind_host,
        )
        return
    from llm_loop.peer.admission import AdmissionStore
    from llm_loop.peer.artifacts import ArtifactStore
    from llm_loop.peer.auth import NonceCache, PeerAuthenticator
    from llm_loop.peer.pair import secret_key_from_store
    from llm_loop.peer.service import PeerService
    from llm_loop.peer.store import PeerStore
    from llm_loop.tools.builtin.peer_tools import default_node_id
    from llm_loop.web.peer_routes import build_peer_router, install_peer_error_handler

    raw_dir = str(getattr(settings, "peer_data_dir", "") or "").strip()
    base_dir = str(getattr(settings, "data_dir", "./data") or "./data")
    data_dir = (
        Path(raw_dir).expanduser().resolve()
        if raw_dir
        else (Path(base_dir).expanduser() / "peer").resolve()
    )
    node_id = str(getattr(settings, "peer_node_id", "") or "").strip() or default_node_id()
    display_name = str(getattr(settings, "peer_display_name", "") or "").strip() or None
    # 空 peer_kinds = 不开放任何 kind（manifest.kinds=[]，控制端前置校验即拒绝）。
    # 不用 None（那会落到 KINDS 的 default_enabled 集合，等于默认开放）。
    enabled_kinds = {
        item.strip()
        for item in str(getattr(settings, "peer_kinds", "") or "").split(",")
        if item.strip()
    }
    store = PeerStore(data_dir)
    service = PeerService(
        store=store,
        admissions=AdmissionStore(data_dir),
        artifacts=ArtifactStore(data_dir / "artifacts"),
        node_id=node_id,
        display_name=display_name,
        enabled_kinds=enabled_kinds,
        write_root=str(getattr(settings, "peer_write_root", "") or "").strip() or None,
    )
    def _secret_for(candidate: str):
        # 契约：secret_for 返回 bytes（auth.sign 直接拿它做 HMAC key）；
        # store.read_secret 是 hex 文本，必须经 secret_key_from_store 解码。
        stored = store.read_secret(candidate)
        if not stored:
            return None
        try:
            return secret_key_from_store(stored)
        except ValueError:
            return None

    # 主 Web 与独立 peer_serve 共用 PeerStore/nonce 目录；跨进程与重启均保留重放账本。
    authenticator = PeerAuthenticator(
        secret_for=_secret_for, nonce_cache=NonceCache(persist_dir=store.root)
    )
    install_peer_error_handler(app)
    app.include_router(build_peer_router(service=service, authenticator=authenticator))
    # 进程启动即收敛上一次中断留下的中间态（不自动重跑）：主 app 与独立 peer_serve
    # 共用同一 data_dir，谁先起来谁负责收敛，避免中间态永久悬挂。
    recovered = service.recover_interrupted()
    logger.info(
        "peer routes mounted: node_id=%s data_dir=%s kinds=%d recovered=%d",
        node_id,
        data_dir,
        len(enabled_kinds),
        len(recovered),
    )


def _effective_request_origin(scope) -> str:
    """Build the browser-visible request Origin for exact CSRF comparison.

    Proxy scheme is trusted only from a loopback immediate peer (the supported
    local cloudflared/reverse-proxy topology). Host remains the HTTP Host header
    seen by the application, preserving public-domain and explicit-port identity.
    """
    scheme = str(scope.get("scheme") or "http").lower()
    client = scope.get("client")
    peer = str(client[0]) if isinstance(client, (tuple, list)) and client else ""
    if is_loopback(peer):
        forwarded = _scope_header(scope, b"x-forwarded-proto").split(",", 1)[0].strip().lower()
        if forwarded in {"http", "https"}:
            scheme = forwarded
    host = _scope_header(scope, b"host")
    if not host:
        return ""
    try:
        return normalize_origin(f"{scheme}://{host}", default_scheme=scheme)
    except ValueError:
        return ""


class _OriginGuardMiddleware:
    """P2-1(2026-08-15，审计发现)：回环豁免部署的跨站写防护.

    默认本机部署也不能把“所有 loopback host”当同源：scheme/host/port 任一不同都
    是不同浏览器 Origin。mutating 请求带 Origin 时，只接受当前请求的精确同源，
    或 WEB_ORIGIN_ALLOWLIST 明确列出的完整 Origin；无 Origin（curl/脚本/服务器间）
    与非 mutating 方法不受影响。

    隧道/反代场景可显式列出公网 Origin；裸域名兼容项按 HTTPS 解释。allowlist
    比较保留 scheme + host + 非默认 port，避免 host-only 白名单把同主机其它端口
    的不可信页面误当成已授权写来源。
    """

    def __init__(self, app):
        self.app = app
        # 启动期读取一次（env 在 main() 中 load_env_file 后、build_app 前已装配）
        self.origin_allowlist = configured_origin_allowlist()

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method") in _MUTATING_METHODS:
            origin = ""
            for k, v in scope.get("headers") or []:
                if k == b"origin":
                    origin = v.decode("utf-8", errors="replace").strip()
                    break
            if origin:
                try:
                    browser_origin = normalize_origin(origin)
                except ValueError:
                    browser_origin = ""
                request_origin = _effective_request_origin(scope)
                if not browser_origin or (
                    browser_origin != request_origin and browser_origin not in self.origin_allowlist
                ):
                    body = (
                        '{"error":"foreign_origin_forbidden","detail":'
                        '"跨站 Origin 拒绝（写请求仅接受当前同源或显式完整 Origin 白名单）。"}'
                    ).encode()
                    await send({
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [(b"content-type", b"application/json; charset=utf-8")],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
        await self.app(scope, receive, send)


class _CanonicalOriginMiddleware:
    """P0(2026-09-30): 公网 http→https 与别名主机名→canonical 308 归一.

    事故背景: 同一浏览器在 https://llmfirstloop.com 登录成功(Secure cookie),
    但历史记录/自动补全里还存在 http:// 或 https://app.llmfirstloop.com 入口。
    http 请求不携带 Secure cookie、别名主机名的 cookie 边界不同,于是同一用户
    "登录成功又被弹回登录页"交替出现(web.log favicon.svg 200/303 交替)。

    规则(全部满足才 308):
    - ASGI http 且「immediate peer 是 loopback」**或**「本进程 WEB_HOST 绑定本身是
      loopback」(绑定边界: 服务只可能被本机进程直连,头伪造面与原方案等价;
      真实缺陷修复 2026-09-30 P0: uvicorn ProxyHeadersMiddleware 先于本中间件把
      scope["client"] 改写成 X-Forwarded-For 的公网 IP,原 is_loopback(peer) 对
      公网流量恒 False,308 从未在公网触发,仅本地模拟直连测试暴露过假阳性);
    - 带可信 x-forwarded-proto 头(本地直连无此头,完全不受影响);
    - proto=http → 升级 https;或 host(去端口)≠ WEB_CANONICAL_HOST 且是
      canonical 或其子域 → 归一到 canonical。
    308 永久重定向且保留方法/请求体,POST /auth/login 等表单无缝升级。
    """

    def __init__(self, app):
        self.app = app
        self._canonical = canonical_host()
        self._listener_loopback = is_loopback(os.environ.get("WEB_HOST", "127.0.0.1"))

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not self._canonical:
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        peer = str(client[0]) if isinstance(client, (tuple, list)) and client else ""
        if not (self._listener_loopback or is_loopback(peer)):
            await self.app(scope, receive, send)
            return
        forwarded = _scope_header(scope, b"x-forwarded-proto").split(",", 1)[0].strip().lower()
        if not forwarded:
            await self.app(scope, receive, send)
            return
        host = _scope_header(scope, b"host")
        try:
            host_name, _, port = host.partition(":")
            host_name = host_name.strip().strip("[]").lower()
            host_name = host_name.encode("idna").decode("ascii")
        except (UnicodeError, AttributeError):
            host_name = ""
        scheme_upgrade = forwarded == "http"
        host_is_alias = (
            bool(host_name)
            and host_name != self._canonical
            and (host_name.endswith(f".{self._canonical}"))
        )
        if not scheme_upgrade and not host_is_alias:
            await self.app(scope, receive, send)
            return
        target_scheme = "https"
        target_host = self._canonical if host_is_alias or host_name == self._canonical else host_name
        if not target_host:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "/") or "/"
        query = scope.get("query_string", b"").decode("latin-1", errors="replace")
        location = f"{target_scheme}://{target_host}{path}"
        if query:
            location += f"?{query}"
        # 端口仅当 Host 显式带非默认端口时保留(本地测试拓扑);公网 443 隐含。
        if port and port not in {"80", "443"}:
            location = f"{target_scheme}://{target_host}:{port}{path}"
            if query:
                location += f"?{query}"
        await send({
            "type": "http.response.start",
            "status": 308,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"location", location.encode("latin-1", errors="replace")),
                (b"cache-control", b"public, max-age=86400"),
            ],
        })
        await send({"type": "http.response.body", "body": b"permanent redirect"})


def _local_stack_preflight() -> bool:
    """本地语音栈 preflight：本机 `mlx-audio` 可达（CAP-14）。

    fail-safe：不可达/超时 → False（REST A1 返回 503），**不静默伪装可用**。
    浏览器不直连该端口；仅受信服务端回环探测（SEC-08）。
    """
    import httpx

    from llm_loop.realtime.local_voice_stack_transport import DEFAULT_MLX_AUDIO_BASE

    try:
        response = httpx.get(f"{DEFAULT_MLX_AUDIO_BASE}/v1/models", timeout=1.0)
    except Exception:  # noqa: BLE001 - 本地服务未起：显式缺项
        return False
    return response.status_code < 400


def _build_realtime_commit_sink(app: FastAPI):
    """M3：视觉提交 commit_sink（复用现有 Web 任务提交入口，不新造队列/线程）。

    真实调用链：
    ``HumanTurnQueue.enqueue``（durable 单例，``app.state.human_turn_queues`` 按
    data_dir 缓存，缺省时按 routes._human_turn_queue 同构构造）→
    ``dispatch_claim``（浏览器 /api/v1/chat/queue/dispatch 或服务端
    QueueServerFallback 竞争领取，原子 FIFO 单赢家）→ 正式执行：
    浏览器领取方经 /chat/stream（实时视觉 facts 由**服务端冻结值**注入 run 输入，
    浏览器不重建、不补传），服务端兜底经 ``QueueServerFallback._execute_claimed``
    直接 ``runner.start(user_metadata={"attachments": 冻结 facts, ...})``。

    只送入「已提交文本 + 视觉证据 refs（独立结构化字段 attachment_facts）」：
    - ``message`` = 用户终稿原文（不修改、不拼接视觉注记）；
    - ``attachment_facts[0]`` = 视觉证据结构化注记（evidence_refs + 帧公共事实）；
    - ``origin=realtime_visual`` + ``origin_operation_id=turn_id`` 机械溯源；
    - 返回 ``queue_id`` 作为 task_ref；入队失败抛出（runtime 如实回 503
      ``task_submit_failed``，不伪造 turn.committed）；
    - P2-9a：入队前校验目标会话存在（``engine.session.exists``），不存在即拒绝
      ——不产生 durable 队列中永不可执行的项（如前端 fallback "local"）。
    """
    from pathlib import Path as _Path

    from llm_loop.realtime.keyframe_pipeline import CommitRecord
    from llm_loop.web.human_turn_queue import HumanTurnQueue

    def _sink(record: CommitRecord) -> str:
        if not getattr(record, "session_id", ""):
            raise ValueError("realtime commit sink requires a session_id")
        engine = app.state.engine
        # P2-9a（审查 2026-10-25 第 9 条，服务端部分）：目标会话不存在（如前端
        # 无会话时 fallback "local"）→ 拒绝入队，绝不产生 durable 队列中永不可
        # 执行的项。无法核实存在性（engine 未装配 session store）同样拒绝
        # （fail-closed：生产 LoopEngine 恒有 engine.session）。
        session_store = getattr(engine, "session", None)
        if session_store is None or not session_store.exists(str(record.session_id)):
            raise ValueError("realtime commit sink target session does not exist")
        data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
        key = str(_Path(str(data_dir)).expanduser().resolve())
        store = getattr(app.state, "human_turn_queues", None) or {}
        hq = store.get(key)
        if hq is None:
            from llm_loop.web.routes import _queue_claim_state

            hq = HumanTurnQueue(
                data_dir,
                claim_state_probe=lambda sid, qid: _queue_claim_state(engine, sid, qid),
            )
            store[key] = hq
            app.state.human_turn_queues = store  # 与请求侧单例同 key 同构造，后续复用
            # V12-P0-529-B3：唯一队列实例绑定到 engine（已有不同实例即拒绝，fail-closed）。
            from llm_loop.web.overload_handoff import bind_overload_handoff_queue

            bind_overload_handoff_queue(engine, hq)
        evidences = tuple(getattr(record, "visual_evidence", ()) or ())
        item = hq.enqueue(
            str(record.session_id),
            record.text,
            attachment_facts=[
                {
                    "kind": "realtime_visual_evidence",
                    "media_session_id": record.media_session_id,
                    "turn_id": record.turn_id,
                    "evidence_refs": [e.content_ref for e in evidences],
                    "frames": [e.to_public_dict() for e in evidences],
                }
            ],
            origin="realtime_visual",
            origin_operation_id=record.turn_id,
        )
        return str(item.get("queue_id") or "")

    return _sink


def _include_api_routers(app: FastAPI, router) -> None:
    # 鉴权是请求级策略：同一进程允许 direct-loopback 无登录访问，同时要求
    # 公网域名/隧道请求使用浏览器 session 或 Bearer。
    app.include_router(router, dependencies=[Depends(require_api_key)])
    from llm_loop.web.task_center_routes import router as task_center_router

    app.include_router(task_center_router, dependencies=[Depends(require_api_key)])


def build_app(settings=None, engine=None) -> FastAPI:
    """装配 FastAPI 应用（薄壳）。

    - settings=None 时复用 load_settings（env 装配，与 CLI 同源）。
    - engine 显式传入时跳过真实装配（测试注入 FakeLLM 引擎）。
    app.state.engine 持有单引擎实例（装配一次复用全部请求，不每请求重建）。
    """
    if engine is None:
        if settings is None:
            settings = load_settings()
        engine = build_engine(settings)

    # S3-1/P2-6a（建议书 2026-10-25）：默认关闭 openapi/docs/redoc——未认证
    # 泄露完整路由清单；LFL_WEB_OPENAPI=1 时恢复（本地调试用）。
    _openapi_enabled = os.environ.get("LFL_WEB_OPENAPI", "").strip() == "1"
    app = FastAPI(
        title="llm-first-loop-web",
        version="0.6.6",
        default_response_class=UTF8JSONResponse,
        openapi_url="/openapi.json" if _openapi_enabled else None,
        docs_url="/docs" if _openapi_enabled else None,
        redoc_url="/redoc" if _openapi_enabled else None,
    )
    app.state.engine = engine
    # Default OFF. A single preconfigured Web session can use the admin-once
    # CAS plan or the existing separately signed operator plan.
    app.state.task_budget_web_canary = load_operator_web_canary(engine)
    # Central Run admission fence (see canary.restricted_session_id).
    engine._task_budget_restricted_session_id = restricted_session_id(
        app.state.task_budget_web_canary
    )
    app.state.web_sessions = WebSessionStore()
    app.state.login_rate_limiter = LoginRateLimiter()
    # Login/logout/status are deliberately public; all engine/data APIs stay behind
    # the protected router below when public exposure is enabled.
    app.include_router(auth_router)
    # DESIGN-20261107 T5：peer 受控端面（默认关；LFL_PEER_ENABLED=1 才挂）
    _peer_settings = settings if settings is not None else getattr(engine, "settings", None)
    if _peer_settings is not None and getattr(_peer_settings, "peer_enabled", False):
        _mount_peer_routes(app, _peer_settings)
    # P2-1: 跨站写防护（ASGI 中间件，mutating + 非回环 Origin → 403）
    app.add_middleware(_OriginGuardMiddleware)

    # T5.1: 会话级并发锁装配（spec.md 5.4.1，默认开启，SESSION_CONCURRENCY_LOCK=false 退化为无锁）
    _lock_enabled = os.environ.get("SESSION_CONCURRENCY_LOCK", "true").strip().lower() in ("true", "1", "")
    app.state.session_locks = {} if _lock_enabled else None

    # 鉴权是请求级策略：同一进程允许 direct-loopback 无登录访问，同时要求
    # 公网域名/隧道请求使用浏览器 session 或 Bearer。
    _include_api_routers(app, router)

    # 实时多模态（realtime_multimodal，M1 服务端骨架）：媒体会话登记 + REST 生命周期 +
    # 控制通道 WS。WS 握手在 accept 前显式鉴权（复用 auth），失败即拒绝且不建副作用。
    from llm_loop.realtime.media_registry import MediaSessionRegistry
    from llm_loop.web.realtime_routes import router as realtime_router
    from llm_loop.web.realtime_ws import register_realtime_ws

    app.state.realtime_media_sessions = MediaSessionRegistry()
    app.state.realtime_preflight = _local_stack_preflight

    # M3 收尾：生产装配视觉证据链——registry 按 media_session 隔离惰建 pipeline
    # （帧字节进既有 WorkspaceArtifactStore(data_dir)，与 factory/routes 同一模式）；
    # commit_sink 复用现有 Web 任务提交入口（HumanTurnQueue，见 _build_realtime_commit_sink）。
    # 装配后 WS 的 visual 消息不再 fail-safe 503（仅测试/显式禁用路径仍可 503）。
    from llm_loop.realtime.keyframe_pipeline import KeyframeServiceRegistry
    from llm_loop.workspace.artifacts import WorkspaceArtifactStore

    def _realtime_artifact_store():
        data_dir = getattr(getattr(engine, "settings", None), "data_dir", "./data")
        return WorkspaceArtifactStore(data_dir)

    def _realtime_workspace_root() -> str:
        # engine.workspace_root 由启动装配（_activate_default_workspace）设定；兜底 CWD。
        return str(getattr(engine, "workspace_root", "") or "") or str(Path.cwd())

    app.state.realtime_keyframes = KeyframeServiceRegistry(
        artifact_store_factory=_realtime_artifact_store,
        workspace_root_factory=_realtime_workspace_root,
    )
    app.state.realtime_commit_sink = _build_realtime_commit_sink(app)

    app.include_router(realtime_router, dependencies=[Depends(require_api_key)])
    register_realtime_ws(app)

    # v1（原版 M37 前端 /static）已弃用：保留 static/ 历史产物，但不再挂载路由。

    # Web V2（React+TS，2026-08-15，对齐 DeepSeek Harness Web 端）：
    # 独立目录 webui/（独立分支 feature/web-v2），构建产物挂载 /ui/v2 与原版 / 并存。
    # 原版代码/资源保留不删不改；UI_V2_DIR 可覆盖（测试注入）；产物缺失时不挂载（零影响）。
    _ui_v2_dir = Path(os.environ.get("UI_V2_DIR", "") or Path(__file__).resolve().parents[3] / "webui" / "dist")
    if Path(_ui_v2_dir).is_dir():
        @app.middleware("http")
        async def _ui_v2_auth_gate(request: Request, call_next):
            # Mounted StaticFiles does not inherit APIRouter dependencies. Protect it
            # explicitly so unauthenticated users cannot load the application shell/assets.
            if (
                request_auth_required(request)
                and request.url.path.startswith("/ui/v2")
                and not request_authenticated(request)
            ):
                # P1(2026-09-30): 弹回登录页时记录 host/scheme/cookie 存在性——
                # 2026-09-30 事故里 access log 无 Host,双域名/http 混用定位耗时
                # 数小时。只记布尔与头名,不落任何 token 值。
                logger.info(
                    "auth_gate_redirect host=%s xfp=%s cookie_present=%s path=%s",
                    request.headers.get("host", "-"),
                    request.headers.get("x-forwarded-proto", "-"),
                    SESSION_COOKIE_NAME in request.cookies,
                    request.url.path,
                )
                from urllib.parse import quote

                target = request.url.path
                if request.url.query:
                    target += "?" + request.url.query
                return RedirectResponse(
                    url="/login?next=" + quote(target, safe="/"),
                    status_code=303,
                )
            return await call_next(request)

        app.mount("/ui/v2", StaticFiles(directory=str(_ui_v2_dir), html=True), name="ui-v2")

        # Web V2 缓存策略：index.html 不缓存（迭代频繁，浏览器必须每次拉新；
        # 此前仅 ETag 时部分浏览器刷新不重新验证导致"刷新没变化"）。JS/CSS 带
        # 内容 hash，命中缓存安全；仅作用于 /ui/v2/ 静态路径，不影响 API。
        @app.middleware("http")
        async def _ui_v2_no_cache(request: Request, call_next):
            response = await call_next(request)
            if request.url.path.startswith("/ui/v2/"):
                response.headers["Cache-Control"] = "no-store"
            return response

    # P0(2026-09-30): http→https + 别名主机名→canonical 308 归一。必须在所有
    # @app.middleware("http") 装饰器（auth gate / no-cache）之后注册——Starlette
    # 后注册者在更外层——否则 auth gate 会先以未认证 303 抢答，归一永远不执行
    # （首版实现即栽在此：/ui/v2/ 的 http 请求被 auth gate 303 到相对路径 /login，
    # 仍停留在 http）。
    app.add_middleware(_CanonicalOriginMiddleware)
    # P1-4b（建议书 2026-10-25）：Host 头白名单（DNS rebinding 独立防线）。
    # 最后注册 = 最外层：先于 canonical 308 / auth gate / 路由拒绝非法 Host。
    app.add_middleware(HostGuardMiddleware)

    return app


def _install_exit_signal_log() -> None:
    """P1-3-R1: web 退出信号记录（对齐 feishu `_log_exit` 范式，仅记录不改变退出行为）.

    SIGTERM/SIGINT/SIGHUP 到达时追加写 `data/web_exit.log`（时刻/pid/信号名）。
    fail-open：写失败静默、信号注册异常不阻塞启动。
    """
    import contextlib
    import signal

    exit_log_path = os.path.join(os.environ.get("DATA_DIR", "data"), "web_exit.log")

    def _log_web_exit(reason: str) -> None:
        try:
            with open(exit_log_path, "a", encoding="utf-8") as f:
                f.write(f"{system_local_now().isoformat()} pid={os.getpid()} {reason}\n")
        except OSError as exc:  # fail-open：退出日志写失败不影响启动
            logger.debug("退出日志写失败（fail-open）: %s", exc)

    def _on_signal(signum, frame):  # noqa: ARG001 — signal handler 签名固定
        try:
            name = signal.Signals(signum).name
        except (ValueError, AttributeError):
            name = str(signum)
        _log_web_exit(f"收到信号 {signum} ({name})")

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    with contextlib.suppress(AttributeError, ValueError, OSError):
        signal.signal(signal.SIGHUP, _on_signal)  # 终端关闭保护


def _register_stack_dump_signal() -> None:
    """SIGUSR1 → faulthandler 全线程栈转储到 stderr（进 web.log）.

    2026-09-23 CPU 失控诊断：活动 run 期间 web 持续 ~100% CPU 但外部采样
    （sample/top）无法归属——SIGUSR1 按需转储 Python 栈，零常驻开销。
    操作员：kill -USR1 <web_pid>。
    """
    import signal

    try:
        import faulthandler

        faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True)
        logger.info("stack dump signal registered: SIGUSR1 -> stderr")
    except (ImportError, OSError, ValueError):  # pragma: no cover - 非 POSIX/受限环境
        logger.warning("faulthandler SIGUSR1 注册失败（诊断不可用，不影响服务）")


def _build_hq(engine: Any, settings: Any):
    """生产装配队列单例（SA-RESUME-20261125 M0）：与请求侧惰性构造同源同构造.

    盖章 engine.workspace_root（与 QueueServerFallback 派发身份同源），并注入
    legacy 条目 identity owner 归属证明（未知/歧义 fail-closed HOLD，P1-2
    收口）；claim_state_probe 以正式 run/EventStore 事实为回滚权威；按
    resolved data_dir 缓存键与请求侧共享同一实例。
    """
    from llm_loop.web.human_turn_queue import HumanTurnQueue
    from llm_loop.web.routes import _queue_claim_state, _queue_workspace_options

    data_dir = str(Path(str(getattr(settings, "data_dir", "./data"))).expanduser().resolve())
    return HumanTurnQueue(
        data_dir,
        claim_state_probe=lambda sid, qid: _queue_claim_state(engine, sid, qid),
        **_queue_workspace_options(engine),
    )


def main(*, workspace_root: str | None = None) -> None:
    """服务启动入口（python -m llm_loop.web）."""
    # R1（RUNTIME-SOT-WIRE）: workspace 身份守卫——错配时 shadow 仅告警/enforce 拒绝启动。
    # 锚定 CWD（与下方 .env 同约定）；模块 repo 与 CWD 不一致 = 共享 venv/PYTHONPATH 串区。
    from llm_loop.runtime.identity import enforce_identity

    enforce_identity(Path.cwd())
    # 补齐手动启动缺口：shell 未注入 .env 时也能可靠读配置（MCP_SERVERS 等）。
    # 锚定 CWD（与 data_dir="./data" 同约定，重启脚本均 cd 到各自项目根）；
    # 不可用默认 __file__ 锚定（历史事故防御，机制保留）——双区时代共享代码曾让旧主区进程
    # 误读本区 .env 的 WEB_PORT/LFL_DATA_DIR；现本区即唯一区（2026-09-29 主区退役），cwd 锚定
    # 仍是正确语义（服务一律从本仓库根启动）。
    from llm_loop.runtime.resolver import legacy_env_snapshot

    _env_file = Path(legacy_env_snapshot().get("LFL_ENV_FILE") or Path.cwd() / ".env").expanduser().resolve()
    os.environ.setdefault("LFL_ENV_FILE", str(_env_file))
    load_env_file(_env_file)
    # V12-B6：启动隔离闸——**任何写入 / engine 初始化之前**只读核验 source/runtime/config/
    # data 一致性（无生产路径/链接混用；未知即拒绝）。C3 只授权了 manifest 写入；本闸覆盖
    # record_process_start / write_runtime_manifest / build_engine 等全部写盘入口。
    # 合法受管双根（显式 LFL_RUNTIME_ROOT / 受管部署记录绑定）不受影响；不新增平台。
    from llm_loop.web.runtime_isolation import verify_startup_isolation

    _isolation = verify_startup_isolation(cwd=Path.cwd(), env_file=_env_file)
    if not _isolation["ok"]:
        print(
            f"❌ [web][STARTUP_ISOLATION_DENIED] {'; '.join(_isolation['reasons'])}",
            file=sys.stderr,
        )
        raise SystemExit(2)
    logger.info("startup isolation verified: %s", _isolation["facts"])
    # P0(2026-09-30): llm_loop.* INFO 日志可见化——auth_gate_redirect 等诊断日志
    # 依赖 root logger,而 root 默认 WARNING 把 INFO 全吞(web.log 只有 uvicorn access
    # 行,事故定位缺 Host/scheme 线索数小时)。仅配 llm_loop 命名空间,第三方库不受影响。
    _diag_logger = logging.getLogger("llm_loop")
    _diag_logger.setLevel(logging.INFO)
    if not _diag_logger.handlers:
        _handler = logging.StreamHandler(sys.stderr)
        _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        _diag_logger.addHandler(_handler)
    # P1 route attribution: 服务入口本身是 route 的权威事实；显式 LFL_ROUTE 仍优先。
    os.environ.setdefault("LFL_ROUTE", "web")
    # V12-B8 F1：以下**全部只读检查**（绑定/授权、config、target、第二写方）必须先于
    # 任何持久写（manifest / proc_versions / audit 探测 / knowledge baseline）与 engine。
    # 拒绝路径因此零持久副作用、零 engine（C5 缺口1「拒绝后写盘」的根因即此处顺序）。
    host = os.environ.get("WEB_HOST", "127.0.0.1").strip()
    # 2026-09-24 修正: 默认端口 8903（.env WEB_PORT=8903 固化，唯一区既定端口）——
    # 旧默认 8902 属已退役主区残留，环境未带 WEB_PORT 直启时会错绑。
    port = int(os.environ.get("WEB_PORT", "8903").strip())

    try:
        validate_binding(host)
        validate_auth_require()  # P2-1: WEB_AUTH_REQUIRE=1 无 key → 拒绝启动（fail-closed）
        validate_origin_allowlist()  # P3: allowlist 非空（公网暴露意图）无 key → 拒绝启动（fail-closed）
    except (RuntimeError, ValueError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(2) from None

    try:
        settings = load_settings()
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(2) from None

    # V12-B6：engine 初始化前再核一次 config↔data 一致性（settings 解析出的 data_dir 必须
    # 与 identity 解析一致；否则隔离实例会在 build_engine 时写错根）。仍为零副作用只读。
    _isolation_settings = verify_startup_isolation(
        cwd=Path.cwd(),
        env_file=_env_file,
        settings_data_dir=str(getattr(settings, "data_dir", "") or ""),
    )
    if not _isolation_settings["ok"]:
        print(
            f"❌ [web][STARTUP_ISOLATION_DENIED] {'; '.join(_isolation_settings['reasons'])}",
            file=sys.stderr,
        )
        raise SystemExit(2)

    # V12-B8 F3：第二写方（DATA_DIR / LFL_DATA_DIR / 已解析配置 / 文件级覆盖）分裂或不可判定
    # → 必须拒绝启动。该裁决由 C6 的 ``writer_root_gate`` 在下方
    # ``write_runtime_manifest_checked`` 内执行（先于其任何生产数据副作用），并按实例身份
    # 区分：受管绑定实例只进诊断（不误拦合法受管双根/升级入口、不静默重绑），其余实例一律
    # 拒绝。本入口**不重复实现**第二套判定（避免策略漂移与误拦）；其 reasons 与授权拒绝
    # 同路处置（下方非零退出、零 engine、零后续写）。
    #
    # ── 只读检查段结束；以下为**首个持久写** ──
    # V12-B8 F2：manifest 授权 + 落盘（写时复授权 → 关 TOCTOU）。分类与 C4
    # ``write_manifest_checked`` 同口径：
    #   reasons 非空 = 授权拒绝 → 非零退出，零 engine、零后续写；
    #   reasons 空且 path=None = 未落盘但无授权问题（观测事实缺失）→ R3 fail-open 继续；
    #   OSError = 落盘 I/O 故障 → R3 fail-open 继续；
    #   checked 入口缺失 / 契约不符 / 非 I/O 异常 = 无法判定写授权 → fail-closed 拒绝启动
    #   （base manifest 无任何写授权，且 ps 不可用时 ``_existing_live_service_manifest``
    #    fail-open 会覆盖存活持有者——未知即不得写、不得起）。
    from llm_loop.runtime import manifest as _manifest_mod

    _checked = getattr(_manifest_mod, "write_runtime_manifest_checked", None)
    if _checked is None:
        print(
            "❌ [web][MANIFEST_WRITE_AUTHORITY_UNAVAILABLE] "
            "llm_loop.runtime.manifest.write_runtime_manifest_checked 缺失："
            "无法判定 manifest 写授权（拒绝启动，零写盘、零 engine）",
            file=sys.stderr,
        )
        raise SystemExit(2)
    try:
        _checked_result = _checked("web")
    except OSError as exc:
        logger.warning(
            "[web][MANIFEST_WRITE_FAILED] 落盘 I/O 故障，按 R3 fail-open 继续：%s", exc
        )
        _checked_result = (None, [])
    except Exception as exc:  # noqa: BLE001 — 非 I/O 异常（含授权判定内部错误）→ fail-closed
        print(
            f"❌ [web][MANIFEST_WRITE_UNEXPECTED] {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    try:
        _mf_path, _mf_reasons = _checked_result
        if not isinstance(_mf_reasons, (list, tuple)):
            raise TypeError(f"reasons 类型不符: {type(_mf_reasons).__name__}")
    except (TypeError, ValueError) as exc:
        print(
            f"❌ [web][MANIFEST_WRITE_CONTRACT_MISMATCH] {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    if _mf_reasons:
        print(
            f"❌ [web][MANIFEST_WRITE_DENIED] {'; '.join(str(r) for r in _mf_reasons)}",
            file=sys.stderr,
        )
        raise SystemExit(2)
    # C6 结果对象的 ``failure`` = 授权之后的普通观测/落盘故障（R3 可观测 fail-open）：
    # 必须打到诊断面，但不拒启动。写时授权翻转（TOCTOU）已走上面的 reasons 拒绝分支。
    _mf_failure = getattr(_checked_result, "failure", None)
    if _mf_failure:
        logger.warning(
            "[web][MANIFEST_WRITE_FAILED] 观测/落盘故障，按 R3 fail-open 继续：%s", _mf_failure
        )
    if _mf_path is None:
        logger.warning(
            "[web][MANIFEST_NOT_PERSISTED] 未落盘但无授权问题，按 R3 fail-open 继续"
        )

    # EVO-20260811-f94e5306: 记录进程启动版本（一致性检测）——置于 manifest 授权写之后，
    # 保证任一授权拒绝路径零持久副作用（proc_versions.jsonl 亦不写）。
    from llm_loop.introspection.proc_version import record_process_start

    record_process_start("web")
    _register_stack_dump_signal()

    engine = build_engine(settings) if workspace_root is None else build_engine(settings, workspace_root=workspace_root)
    app = build_app(settings=settings, engine=engine)
    # SPEC-20260923-queue-recovery：生产入口启动排队恢复巡检——"恢复后自动
    # 继续"的承诺不再依赖浏览器派发循环存活。队列单例预置进 app.state
    # （与请求侧 _human_turn_queue 同 key 构造，复用同一实例）；测试注入
    # 引擎的 build_app 路径不经过这里。
    from llm_loop.web.queue_recovery import QueueServerFallback

    _data_dir = str(Path(str(getattr(settings, "data_dir", "./data"))).expanduser().resolve())
    _hq = _build_hq(engine, settings)
    app.state.human_turn_queues = {_data_dir: _hq}
    # V12-P0-529-B3：生产入口把唯一队列实例绑定到 engine（D 侧
    # engine.overload_handoff_queue；未绑定时 D 侧 fail-closed 不登记交接）。
    from llm_loop.web.overload_handoff import bind_overload_handoff_queue

    bind_overload_handoff_queue(engine, _hq)
    # R2（antidrift_impl 批1）: 收敛回执队列压力 probe 注入（fail-open：读失败→None
    # →回执段如实 unavailable(queue_read_failed)）；CLI/feishu 装配不经此处=不注入。
    def _interjection_pressure_probe(session_id: str):
        try:
            return _hq.interject_pressure(session_id)
        except Exception:
            return None

    engine.interjection_pressure_probe = _interjection_pressure_probe

    _fallback = QueueServerFallback(engine, _hq)
    _fallback.start()
    app.state.queue_server_fallback = _fallback

    # 知识打分闭环：启动后先补 backlog，之后周期巡检；与结算后触发共用 CLI
    # 的跨进程 .run.lock，重复触发只会在锁上排队/跳过，不会重复打分。
    # root 必须与引擎数据根一致：显式 workspace_root 优先，否则服务重启脚本
    # 约定的 CWD（仓库根）；不能用 __file__，否则以 site-packages/外部工作区
    # 部署时会对源码目录建锁、扫错 ledger，页面 pending 永不下降。
    # 测试注入引擎的 build_app 路径不经过这里；PYTEST_CURRENT_TEST 下线程自行禁用。
    # 极端部署（服务从任意子目录启动）可用 LFL_KNOWLEDGE_SCORE_ROOT 显式指定。
    _env_score_root = os.environ.get("LFL_KNOWLEDGE_SCORE_ROOT")
    if _env_score_root:
        _score_root = Path(_env_score_root).expanduser().resolve()
    else:
        _score_root = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
    try:
        _score_interval = float(os.environ.get("LFL_KNOWLEDGE_SCORE_INTERVAL_S") or 120)
    except (TypeError, ValueError):
        logger.warning("LFL_KNOWLEDGE_SCORE_INTERVAL_S 非数字，回退 120s")
        _score_interval = 120.0
    try:
        _score_batch = int(os.environ.get("LFL_KNOWLEDGE_SCORE_BATCH") or 20)
    except (TypeError, ValueError):
        logger.warning("LFL_KNOWLEDGE_SCORE_BATCH 非整数，回退 20")
        _score_batch = 20
    _score_loop = KnowledgeScoreLoop(
        _score_root,
        interval_s=_score_interval,
        limit=_score_batch,
    )
    _score_loop.start()
    app.state.knowledge_score_loop = _score_loop

    # 定期自动归档（2026-10-21）：daemon 线程按周期真跑 workspace.archive_stale
    # 的同一核心例程（判定语义与 CLI 完全一致）；到期判定基于持久状态文件
    # data/reports/archive_stale/auto_state.json——服务重启不会重复跑。
    # 环境变量（LFL_ARCHIVE_STALE_AUTO/DAYS/TICK_S/PERIOD_S）在模块内解析；
    # 测试注入引擎的 build_app 路径不经过这里，PYTEST 下线程自行禁用。
    from llm_loop.workspace.archive_stale import ArchiveStaleLoop

    _archive_loop = ArchiveStaleLoop(_data_dir)
    _archive_loop.start()
    app.state.archive_stale_loop = _archive_loop

    # web-carveout M3（D1）：chatgpt binding 观测面（health probe + alert
    # notifier + webui 路由族）随页面 client 一并剥离至 lfl-web-providers；
    # 中间件 webui 不再挂载（app.state.chatgpt_binding_alert_notifier 移除）。

    import uvicorn

    _install_exit_signal_log()  # P1-3-R1: 退出信号记录（web_exit.log，不改变退出行为）
    # P1: 优雅退出超时（SIGTERM 后最多 10s 内自然退出，< restart_system.sh 的 GRACE_S=15，
    # 避免同步 LLM 长请求阻塞导致 SIGKILL 强杀）
    try:
        uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=10)
    finally:
        # 先停调度线程（daemon，最多等到当前 wait 返回），再关引擎连接。
        _score_loop.stop()
        _score_loop.join(timeout=5)
        _archive_loop.stop()
        _archive_loop.join(timeout=5)
        # P2-4(2026-08-15): 服务退出关闭 LLM 连接（httpx Client 连接池不泄漏）
        engine.close()


if __name__ == "__main__":
    main()
