"""会话持久化 SessionStore（design.md §2.2.2.3 / P1 批次1 FR-P1-SES）.

- 唯一 session_id（UUID）；消息完整序列 JSON 落盘 data/sessions/<session_id>.json
- T24: SessionMeta + Session 元数据字段（title/updated_at/status，version 2 向后兼容）
- T25: 多会话方法 list_sessions/get_meta/search/archive/unarchive/delete
- 删除不销毁已沉淀记忆/压缩档案/审计（来源可溯仍指向 session_id）
"""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import logging
import os
import threading
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from dataclasses import replace as dataclasses_replace
from pathlib import Path
from typing import Any, Literal

from llm_loop.core import session_page_index
from llm_loop.core.message import Message, MessageSource, ToolResultStatus
from llm_loop.core.read_coalescing import ConcurrentRead
from llm_loop.event_log.model import build_message_payload
from llm_loop.event_log.session_types import (  # noqa: F401 — SessionIdConflictError 为 R9-P3-02 re-export（历史导入路径兼容）
    BranchSeed,
    SessionIdConflictError,
)
from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

_IDENTITY_FALLBACK_GUARD = threading.Lock()
_IDENTITY_FALLBACK_LOCKS: dict[str, threading.Lock] = {}

_ACTIVE = "active"
_ARCHIVED = "archived"

# 会话元数据缓存：绝对路径 → (完整文件身份, SessionMeta)。
# 供 _list_sessions_in 复用未变化文件的解析结果；文件落盘 mtime 必变，天然失效。
# Third field is canonical provenance. Display sidecars never authorize topology.
_SESSION_META_CACHE: OrderedDict[str, tuple[tuple[int, int, int, int, int], SessionMeta, bool]] = OrderedDict()
_SESSION_META_CACHE_LOCK = threading.Lock()
# The active workspace has >2.4k session JSON files and the host has >9k
# across workspace roots.  A 2,048-entry process cache caused each refresh to
# re-parse hundreds of unchanged JSON files, delaying unrelated history reads.
# Cache only small SessionMeta projections (not message bodies), with a fixed
# process-wide entry bound.
_SESSION_META_CACHE_MAX = 16384


def _validate_session_id(session_id: str) -> str:
    """会话ID必须是单个文件名组件；保留legacy非UUID ID但禁止路径穿越。"""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("非法 session_id: 不能为空")
    if session_id in {".", ".."} or "/" in session_id or "\\" in session_id or "\x00" in session_id:
        raise ValueError("非法 session_id: 不得包含路径分隔符、NUL 或目录跳转")
    return session_id


class SessionMutationBusyError(RuntimeError):
    """目标会话正被 whole-run lease 占用，管理写必须 fail-fast。"""


class SessionExternalResourceBusyError(RuntimeError):
    """会话仍拥有未终态外部执行；物理删除必须保留其 durable owner facts。"""


class SessionDeletedError(SessionIdConflictError):
    """session_id 已物理删除且不可恢复/复用。"""


class _LeakWriteDeniedError(RuntimeError):
    """agent_trace_leak 3.6: user 身份写入被通道白名单拒绝（enforce 模式）."""


class _FallbackRunGate:
    """无 fcntl 平台的进程内读写门：run=独占，管理事务=共享，全部非阻塞。"""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._readers = 0
        self._writer = False

    def acquire_exclusive(self) -> bool:
        with self._guard:
            if self._writer or self._readers:
                return False
            self._writer = True
            return True

    def release_exclusive(self) -> None:
        with self._guard:
            self._writer = False

    def acquire_shared(self) -> bool:
        with self._guard:
            if self._writer:
                return False
            self._readers += 1
            return True

    def release_shared(self) -> None:
        with self._guard:
            if self._readers:
                self._readers -= 1

# D1: session.created 事件承载的顶层字段（与 Session.to_dict() 对齐，缺失如实置空）
_EVENT_TOP_FIELDS = (
    "version",
    "title",
    "created_at",
    "updated_at",
    "status",
    "parent_id",
    "branch_id",
    "branch_summary",
    "model_override",
    "model_override_source",
    "pinned",
    "channel",
    "fixed_summary",
    "summary_chain",
    "working_state_checkpoint",
)


def _now() -> str:
    return system_local_now().isoformat()


@dataclass
class SessionMeta:
    """会话元数据（FR-P1-SES-01: 不含完整消息内容）."""

    session_id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    status: Literal["active", "archived"]
    last_message_preview: str
    # M56（Web/飞书会话同步）: 缺省向后兼容
    pinned: bool = False   # 置顶
    channel: str = "web"   # 当前展示/跨端来源通道（旧字段，向后兼容）
    origin_channel: str = ""  # 第一条真实 human ingress 的机械来源；不从顶层 channel 猜
    model_override: str | None = None  # 会话级模型 authority；列表只读透传
    parent_id: str | None = None  # 2026-09-22 CPU 契约：agents/tree 等列表消费方经 meta 透传，免全量 load（缺省向后兼容）

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Session:
    """会话聚合（数据约束 6.4）: 保序持有完整消息序列."""

    session_id: str
    messages: list[Message] = field(default_factory=list)
    created_at: str = field(default_factory=_now)
    title: str = ""  # T24: 默认标题（确定性生成，不调 LLM）
    updated_at: str = field(default_factory=_now)
    status: Literal["active", "archived"] = _ACTIVE  # T24: 活跃/归档
    # version 3 分支字段（EVO-20260810-3188682f：会话分支；缺省向后兼容 version 1/2）
    parent_id: str | None = None  # 父会话 id（根会话为 None；fork 时指向来源会话）
    branch_id: str = ""           # 分支标识（根会话为空；fork 生成唯一短 id）
    branch_summary: str = ""      # 分支摘要（fork 时从父会话分叉点后提炼，跨分支情报传递）
    # M48（design §5.3）：会话级模型覆盖（switch_model 工具写入；None = 用装配默认）
    # 旧会话 JSON 缺省 → None（向后兼容，向前兼容 version 1/2/3 三套字段）
    model_override: str | None = None
    # model-admin design §5.3：覆盖来源（"user"=真人选择；None=无覆盖或旧数据）。
    # 仅 source=="user" 的覆盖允许被新会话继承（隐式内部态不跨会话复制）。
    model_override_source: str | None = None
    # M56（Web/飞书会话同步）：version 4 字段，缺省向后兼容
    pinned: bool = False      # 置顶（Web 端会话列表置顶优先）
    channel: str = "web"      # 来源通道: "web" / "feishu:p2p:{open_id}" / "feishu:group:{chat_id}"
    # P1-10（窗口锚定）: 各 provider 的历史窗口锚点（provider_id → sess.messages 索引）。
    # 锚定后历史起点固定（只追加不挤旧, 超预算优先降级中段）, system+历史前缀稳定 →
    # 引擎/服务端前缀缓存命中; 缺省向后兼容（旧 JSON 无键 → {}）
    history_anchors: dict[str, int] = field(default_factory=dict)
    # P4: anchor 的生成 contract（provider_id → {version, model, effective_budget}）。
    # 旧会话没有 provenance 时，当前 build 会把非零 legacy anchor 视为 stale 并按
    # 当前模型/预算重算一次，避免 80K/100K 时代的锚点永久压制后续 1M 模型。
    history_anchor_scopes: dict[str, dict] = field(default_factory=dict)
    # EVO-20260817-b6554376: 投影一致性门闸缓存行（provider_id → {ver, seq, built_hash, ts}）。
    # 精确水印哨兵：ver+seq 匹配而 built_hash 不同 = 非确定性构建/历史被改 → 告警。
    # 缺省向后兼容（旧 JSON 无键 → {}）
    projection_guard: dict[str, dict] = field(default_factory=dict)
    # 2026-08-21 (追加式压缩, version 5): 摘要链——压缩时归档旧历史, 增量摘要尾部追加。
    # 前缀稳定原则（12 实验）: fixed_summary 生成后程序强制不可变; summary_chain 只尾部追加
    # （新摘要追加, 旧摘要不动）→ system+固定摘要+保留历史字节稳定 → 服务端缓存命中。
    # 缺省向后兼容（旧 JSON 无键 → 空）
    fixed_summary: str = ""                       # 核心固定摘要（首次压缩生成, 永不更新）
    summary_chain: list[str] = field(default_factory=list)  # 增量摘要链（尾部追加, 低频合并）
    # S1 selective-evidence canary: internal model-authored fold state. It is
    # persisted out-of-band from messages so it cannot masquerade as a normal
    # assistant turn or trigger tool-consumer retirement. None = zero behavior.
    working_state_checkpoint: dict[str, Any] | None = None

    def to_dict(self) -> dict:
        return {
            "version": 5,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "title": self.title,
            "updated_at": self.updated_at,
            "status": self.status,
            "parent_id": self.parent_id,
            "branch_id": self.branch_id,
            "branch_summary": self.branch_summary,
            "model_override": self.model_override,
            "model_override_source": self.model_override_source,
            "pinned": self.pinned,
            "channel": self.channel,
            "history_anchors": self.history_anchors,
            "history_anchor_scopes": self.history_anchor_scopes,
            "projection_guard": self.projection_guard,  # EVO-20260817-b6554376 投影门闸缓存行
            "fixed_summary": self.fixed_summary,        # 2026-08-21 追加式压缩: 核心固定摘要
            "summary_chain": self.summary_chain,        # 2026-08-21 追加式压缩: 增量摘要链
            "working_state_checkpoint": self.working_state_checkpoint,
            "messages": [
                {
                    "role": m.role,
                    "content": m.content,
                    "source": m.source.value,
                    "tool_call_id": m.tool_call_id,
                    "status": m.status.value if m.status else None,
                    "tool_name": m.tool_name,
                    "error_detail": m.error_detail,
                    "tool_calls": m.tool_calls,
                    "reasoning_content": m.reasoning_content,  # M20 THK-04: 思考链持久化同步
                    "ts": m.ts,  # 2026-08-17: 消息时间戳持久化（web 时间显示数据源）
                    "model_used": m.model_used,  # M51: 模型标签持久化（页脚数据源）
                    "tokens_in": m.tokens_in,  # M52: prompt tokens 持久化
                    "tokens_out": m.tokens_out,  # M52: completion tokens 持久化
                    "tokens_cache_hit": m.tokens_cache_hit,  # M58: 缓存命中持久化
                    "llm_ms": m.llm_ms,  # M59: LLM 耗时持久化
                    "ttft_ms": m.ttft_ms,  # M59: 首 token 延迟持久化
                    "duration_ms": m.duration_ms,  # M59: 工具耗时持久化
                    "metadata": m.metadata,
                }
                for m in self.messages
            ],
        }


def _message_from_dict(d: dict) -> Message:
    status_raw = d.get("status")
    status = None
    if status_raw:
        try:
            status = ToolResultStatus(status_raw)
        except ValueError:
            status = None
    return Message(
        role=d["role"],
        content=d.get("content", ""),
        source=MessageSource(d.get("source", "user")),
        tool_call_id=d.get("tool_call_id"),
        status=status,
        tool_name=d.get("tool_name"),
        error_detail=d.get("error_detail"),
        tool_calls=d.get("tool_calls"),
        reasoning_content=d.get("reasoning_content"),  # M20 THK-04: 旧 JSON 无键 → None 向后兼容
        model_used=d.get("model_used", ""),  # M51: 旧 JSON 无键 → "" 向后兼容
        tokens_in=int(d.get("tokens_in") or 0),  # M52: 旧 JSON 无键 → 0
        tokens_out=int(d.get("tokens_out") or 0),  # M52
        tokens_cache_hit=int(d.get("tokens_cache_hit") or 0),  # M58: 旧 JSON 无键 → 0
        llm_ms=float(d.get("llm_ms") or 0.0),  # M59: 旧 JSON 无键 → 0
        ttft_ms=float(d.get("ttft_ms") or 0.0),  # M59
        duration_ms=float(d.get("duration_ms") or 0.0),  # M59
        ts=float(d.get("ts") or 0.0),  # 时间戳: 旧 JSON 无键 → 0（web 端时间显示兜底）
        metadata=d.get("metadata") or {},
    )


def _make_title(first_user_content: str) -> str:
    """默认标题: 首条用户消息前 30 字符（确定性规则，不调 LLM）."""
    text = first_user_content.strip()
    if not text:
        return ""
    return text[:30]


def first_human_ingress_channel(messages: list[Any]) -> str:
    """Return the first durable human-ingress channel without inferring from Session.channel.

    ``Session.channel`` historically defaulted to ``web`` even for sessions created by
    CLI/eval code.  The per-message ingress credential is the mechanical provenance
    truth and must win when deciding whether another surface may adopt the session.
    """

    for message in messages:
        if isinstance(message, dict):
            role = str(message.get("role") or "")
            metadata = message.get("metadata")
        else:
            role = str(getattr(message, "role", "") or "")
            metadata = getattr(message, "metadata", None)
        if role != "user" or not isinstance(metadata, dict):
            continue
        channel = str(metadata.get("ingress_channel") or "").strip()
        if channel:
            return channel
    return ""


# 所有人类输入通道（与 core/trace_leak/channel_whitelist.INTRINSIC_CHANNELS 同源；
# 核心会话层不反向 import trace_leak，避免层级依赖）。
# Web 可继续这些人类入口的会话；测试/评测/未知来源仍拒绝（fail-closed）。
WEB_SHAREABLE_INGRESS_CHANNELS: frozenset[str] = frozenset({"web", "feishu", "cli", "wecom"})
_LEGACY_SHARED_CHANNEL_PREFIXES = ("web:", "feishu:", "cli:", "wecom:")


def web_shareable_ingress(origin_channel: str = "", channel: str = "") -> bool:
    """Web 能否继续该会话：仅人类入口可共享；测试/评测等来源一律拒绝。"""
    origin = str(origin_channel or "").strip()
    if origin:
        return origin in WEB_SHAREABLE_INGRESS_CHANNELS or origin.startswith(_LEGACY_SHARED_CHANNEL_PREFIXES)
    legacy = str(channel or "").strip()
    return legacy == "web" or legacy.startswith(("feishu:", "cli:", "wecom:"))


def _message_parts(message: Any) -> tuple[str, str, Any]:
    """Return (role, content, metadata) for dict or Message objects."""
    if isinstance(message, dict):
        metadata = message.get("metadata")
        return str(message.get("role") or ""), str(message.get("content") or ""), metadata
    metadata = getattr(message, "metadata", None)
    return str(getattr(message, "role", "") or ""), str(getattr(message, "content", "") or ""), metadata


def message_is_program_origin(message: Any) -> bool:
    """True for program-injected/status/delegated messages that are not a human instruction."""
    _, _, metadata = _message_parts(message)
    if not isinstance(metadata, dict):
        return False
    if metadata.get("program_origin") is True:
        return True
    layer = str(metadata.get("origin_layer") or "").strip()
    return bool(layer) and layer != "user_instruction"


def first_real_user_content(messages: list[Any]) -> str:
    """First genuine human user message text (skips program injections and delegated tasks)."""
    for message in messages:
        role, content, _ = _message_parts(message)
        if role == "user" and content.strip() and not message_is_program_origin(message):
            return content
    return ""


def _subagent_task_excerpt(content: str) -> str:
    marker = "委派任务：\n"
    index = content.find(marker)
    if index < 0:
        return ""
    rest = content[index + len(marker):].lstrip()
    first_line = rest.splitlines()[0].strip() if rest else ""
    return _make_title(first_line)


def _normalized_display_title(stored_title: str, messages: list[Any], session_id: str = "") -> str:
    """Display title: re-derive when the stored title was auto-taken from a program injection.

    Persisted session JSON stays untouched; only the SessionMeta projection is normalized.
    """
    first_user: Any | None = None
    for message in messages:
        role, _, _ = _message_parts(message)
        if role == "user":
            first_user = message
            break
    if first_user is None or not message_is_program_origin(first_user):
        return stored_title
    base = _make_title(_message_parts(first_user)[1])
    if not base or not stored_title.startswith(base):
        return stored_title
    real = first_real_user_content(messages)
    if real:
        return _make_title(real) or stored_title
    metadata = _message_parts(first_user)[2]
    is_subagent = session_id.startswith("subagent_") or (
        isinstance(metadata, dict) and metadata.get("injection_kind") == "subagent_task"
    )
    if is_subagent:
        return _subagent_task_excerpt(_message_parts(first_user)[1]) or "子代理任务"
    return "未命名"


def _display_preview(messages: list[Any]) -> str:
    """Latest meaningful human/assistant text, skipping tool receipts and program injections.

    When no such message exists the preview stays empty rather than surfacing a
    tool receipt or program injection as if it were human/assistant prose.
    """
    for message in reversed(messages):
        role, content, _ = _message_parts(message)
        if role not in ("user", "assistant") or message_is_program_origin(message):
            continue
        if content.strip():
            return content[:80]
    return ""


def _session_meta_from_disk_json(data: dict, fallback_session_id: str) -> SessionMeta:
    """磁盘会话 JSON → SessionMeta（list_sessions 与 parent_id_of 共用同一解析，保证两个入口写入 _SESSION_META_CACHE 的条目构造一致）."""
    messages = data.get("messages", [])
    session_id = data.get("session_id", fallback_session_id)
    return SessionMeta(
        session_id=session_id,
        title=_normalized_display_title(data.get("title") or "未命名", messages, session_id),
        created_at=data.get("created_at", ""),
        updated_at=data.get("updated_at", data.get("created_at", "")),
        message_count=len(messages),
        status=data.get("status", _ACTIVE),
        last_message_preview=_display_preview(messages),
        # M56: pinned/channel 透传（缺省向后兼容）
        pinned=bool(data.get("pinned", False)),
        channel=data.get("channel", "web"),
        origin_channel=first_human_ingress_channel(messages),
        model_override=data.get("model_override"),
        parent_id=data.get("parent_id"),  # 2026-09-22 CPU 契约：agents/tree 经 meta 透传，不再全量 load
    )


def _display_meta_from_index(path: str, key: tuple[int, int, int, int, int]) -> SessionMeta | None:
    data = session_page_index.read_display_meta(path, key)
    if data is None:
        return None
    strings = ("session_id", "title", "created_at", "updated_at", "last_message_preview", "channel", "origin_channel")
    if (any(not isinstance(data.get(name), str) for name in strings)
        or data["session_id"] != os.path.splitext(os.path.basename(path))[0]
        or data.get("status") not in (_ACTIVE, _ARCHIVED)
        or type(data.get("message_count")) is not int or data["message_count"] < 0
        or type(data.get("pinned")) is not bool
        or any(data.get(name) is not None and not isinstance(data[name], str) for name in ("model_override", "parent_id"))
        or len(data["last_message_preview"]) > 80):
        return None
    try:
        return SessionMeta(**data)
    except TypeError:
        return None


_display_session_reads: ConcurrentRead[list[SessionMeta]] = ConcurrentRead()


class SessionStore:
    """会话持久化（JSON 文件，P0 + P1 多会话方法）.

    D1 事件源化: 可选注入 `event_store`（默认 None 零行为）。注入时:
    - save() 内兜底（事件日志不存在则生成 session.created + 全部消息事件，防御层 fail-open）
    - rename/set_pinned/set_channel/archive/unarchive 挂 session.meta_changed
    """

    def __init__(
        self,
        sessions_dir: str | Path,
        *,
        event_store: Any | None = None,
        read_path_source: str = "session_json",
        identity_root: str | Path | None = None,
        identity_history_exists_fn: Callable[[str], bool] | None = None,
        delete_sidecars_fn: Callable[[str], object] | None = None,
        delete_resource_blocker_fn: Callable[[str], str | None] | None = None,
        leak_data_dir: str | Path | None = None,
    ) -> None:
        self._dir = Path(sessions_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._dir_fs = os.path.abspath(os.fspath(self._dir))
        self._identity_root_pinned = identity_root is not None
        self._identity_root = Path(identity_root) if identity_root is not None else self._dir
        self._identity_root.mkdir(parents=True, exist_ok=True)
        self._identity_root_fs = os.path.abspath(os.fspath(self._identity_root))
        self._identity_dir_fs = os.path.join(self._identity_root_fs, ".identity")
        # 2026-09-23 切换会话慢事故：会话级 JSON 读缓存（web 轮询/切换高频
        # load，大会话 1-5MB 重复 parse 0.1-0.8s/次）。键控 (mtime_ns, size)，
        # save/外部变更即失效；FIFO 有界（活跃会话工作集）；命中返回壳副本
        # （messages 列表独立），调用方结构变更互不可见。
        self._session_json_cache: OrderedDict[str, tuple[tuple[int, int, int, int, int], Session]] = OrderedDict()
        self._session_json_cache_lock = threading.Lock()
        self._identity_verified: OrderedDict[str, None] = OrderedDict()
        self._identity_cache_max = 512
        self._identity_cache_guard = threading.Lock()
        self._identity_history_exists_fn = identity_history_exists_fn
        self._delete_sidecars_fn = delete_sidecars_fn
        self._delete_resource_blocker_fn = delete_resource_blocker_fn
        self._leak_data_dir = (
            Path(leak_data_dir).expanduser().resolve()
            if leak_data_dir is not None
            else self._dir.resolve().parent
        )
        self._event_store = event_store
        self._read_path_source = read_path_source
        # P0-4(2026-08-15): 非 POSIX 平台 flock 不可得时的进程内回退锁表
        self._fallback_locks: weakref.WeakValueDictionary[str, threading.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._fallback_run_gates: weakref.WeakValueDictionary[str, _FallbackRunGate] = (
            weakref.WeakValueDictionary()
        )
        self._fallback_locks_guard = threading.Lock()
        # run 内 save 的显式所有权：仅绑定到本轮 load 出来的 Session 对象。
        # 不依赖 ContextVar（ASGI 生成器可跨 Context resume），也不会序列化到 JSON。
        self._run_save_tokens: dict[str, object] = {}
        # EVO-20260920（工作区切换与运行解耦）: sid → (归属目录fs, identity owner key)。
        # 首次物化（create/load/run_lease）时 pin；此后根切换不影响该会话的
        # save 路径 / 锁路径 / 身份归属校验，运行中 run 的落盘始终指向真实归属目录。
        # OrderedDict + cap：非运行中会话 LRU 淘汰（见 _pin_session_location）。
        self._pinned_locations: OrderedDict[str, tuple[str, str]] = OrderedDict()
        self._pinned_locations_cap = 512
        self._pinned_locations_guard = threading.Lock()
        # P3: externally auditable execution generation for the currently active run.
        # The opaque token remains the in-process save capability; generation is identity,
        # never a substitute capability.
        self._run_save_generations: dict[str, str] = {}
        self._run_save_tokens_guard = threading.Lock()

    def _remember_identity_verified(self, session_id: str) -> None:
        """Bound the process-local verified-id cache; durable identity files remain SoT."""
        with self._identity_cache_guard:
            self._identity_verified[session_id] = None
            self._identity_verified.move_to_end(session_id)
            while len(self._identity_verified) > max(1, int(self._identity_cache_max)):
                self._identity_verified.popitem(last=False)

    def _identity_was_verified(self, session_id: str) -> bool:
        """Touch one cached verification fact without weakening durable ownership checks."""
        with self._identity_cache_guard:
            if session_id not in self._identity_verified:
                return False
            self._identity_verified.move_to_end(session_id)
            return True

    def _forget_identity_verified(self, session_id: str) -> None:
        with self._identity_cache_guard:
            self._identity_verified.pop(session_id, None)

    # ── EVO-20260920: 会话归属目录/身份键 pin（工作区切换与运行解耦前提） ──
    def _pin_session_location(self, session_id: str, *, overwrite: bool = True) -> None:
        """在首次物化时记录 sid 的归属目录与 identity owner key（有界缓存）.

        overwrite=True（load/create 物化）：未 pin 时以当前根为准；已 pin 且归属
        文件仍存在（或 sid 运行中持 token）时不重定向——归属以真实落点为准，
        否则跨根 load 会把会话（含运行中 run 的落盘）重定向到当前根，且在
        identity 校验处误判“已被其他工作区占用”。
        overwrite=False（run_lease 准入）：仅 set-if-absent。

        内存契约（P4 plateau）：非运行中会话的 pin 走 LRU 有界淘汰（cap 512），
        运行中（持 run save token）永不淘汰——正确性锚点只属于它们；
        其余 pin 属于 best-effort 归属复用，淘汰后回落当前根语义。
        """
        with self._pinned_locations_guard:
            existing = self._pinned_locations.get(session_id)
            if existing is not None:
                self._pinned_locations.move_to_end(session_id)
                if not overwrite:
                    return
                home_exists = os.path.exists(
                    os.path.join(existing[0], f"{session_id}.json")
                )
                with self._run_save_tokens_guard:
                    run_active = session_id in self._run_save_tokens
                if run_active or home_exists:
                    return
            self._pinned_locations[session_id] = (
                self._dir_fs,
                self._identity_owner_key(),
            )
            while len(self._pinned_locations) > self._pinned_locations_cap:
                with self._run_save_tokens_guard:
                    for victim in self._pinned_locations:
                        if victim not in self._run_save_tokens:
                            del self._pinned_locations[victim]
                            break
                    else:
                        break  # 全部运行中：宁可超限也不破坏正确性

    def _unpin_session_location(self, session_id: str) -> None:
        with self._pinned_locations_guard:
            self._pinned_locations.pop(session_id, None)

    def _session_dir_fs(self, session_id: str) -> str:
        """会话文件/锁文件所在目录：优先归属 pin，未 pin 时退回当前根."""
        pinned = self._pinned_locations.get(session_id)
        return pinned[0] if pinned is not None else self._dir_fs

    def _identity_owner_key_for(self, session_id: str) -> str:
        """身份归属 key：优先归属 pin（运行中 run 切区后仍按原工作区校验）."""
        pinned = self._pinned_locations.get(session_id)
        return pinned[1] if pinned is not None else self._identity_owner_key()

    @property
    def root(self) -> Path:
        """当前会话持久化根；workspace切换时原子更新。"""
        return self._dir

    @property
    def event_store(self) -> Any | None:
        """Read-only event-log dependency used by crash-safe execution helpers."""
        return self._event_store

    def retract_message_by_source_id(
        self,
        source_id: str,
        *,
        session_id_hint: str = "",
        actor: str = "unknown",
        reason: str = "source_recalled",
        retracted_at: str = "",
    ) -> dict[str, Any]:
        """Append exact-source retraction declarations without erasing source history.

        One upstream message may mechanically exist in multiple forked sessions. Exact source
        identity is therefore fanned out to every matching session rather than guessed down to
        one branch. This path never acquires the whole-session management lease: a recall may
        arrive while a run is active; current execution is not retroactively cancelled.
        """
        from llm_loop.core.message_retraction import HUMAN_TURN_SOURCE_ID_KEY
        from llm_loop.event_log.model import EVENT_MESSAGE_RETRACTED

        source_id = str(source_id or "").strip()
        if not source_id:
            return {"status": "invalid_source", "session_id": "", "session_ids": [], "event_id": ""}
        store = self._event_store
        if store is None or getattr(store, "enabled", False) is False:
            return {"status": "event_store_unavailable", "session_id": "", "session_ids": [], "event_id": ""}

        candidates = {
            p.stem
            for p in self._dir.glob("*.json")
            if p.name != self._SHARED_SESSION_FILE
        }
        if session_id_hint:
            candidates.add(session_id_hint)

        matches_by_sid: dict[str, list[Any]] = {}
        already_by_sid: dict[str, Any] = {}
        for sid in sorted(candidates):
            try:
                events = store.read(sid)
            except Exception:
                continue
            for event in events:
                payload = getattr(event, "payload", {}) or {}
                if (
                    getattr(event, "type", "") == EVENT_MESSAGE_RETRACTED
                    and str(payload.get("source_id") or "") == source_id
                ):
                    already_by_sid[sid] = event
                if getattr(event, "type", "") != "message.appended":
                    continue
                metadata = payload.get("metadata") if isinstance(payload, dict) else None
                if (
                    str(payload.get("role") or "") == "user"
                    and isinstance(metadata, dict)
                    and str(metadata.get(HUMAN_TURN_SOURCE_ID_KEY) or "") == source_id
                ):
                    matches_by_sid.setdefault(sid, []).append(event)

        target_sids = sorted(matches_by_sid)
        if not target_sids:
            return {"status": "not_found", "session_id": "", "session_ids": [], "event_id": ""}

        appended_events: list[Any] = []
        for sid in target_sids:
            if sid in already_by_sid:
                continue
            message_event = matches_by_sid[sid][0]
            payload = getattr(message_event, "payload", {}) or {}
            appended = store.append(
                sid,
                EVENT_MESSAGE_RETRACTED,
                {
                    "source_id": source_id,
                    "msg_seq": payload.get("index"),
                    "actor": str(actor or "unknown"),
                    "reason": str(reason or "source_recalled"),
                    "retracted_at": str(retracted_at or ""),
                },
            )
            if appended is None:
                return {
                    "status": "write_failed",
                    "session_id": sid,
                    "session_ids": target_sids,
                    "event_id": "",
                }
            appended_events.append(appended)

        if appended_events:
            return {
                "status": "retracted",
                "session_id": target_sids[0],
                "session_ids": target_sids,
                "event_id": str(getattr(appended_events[0], "event_id", "") or ""),
            }
        first = already_by_sid[target_sids[0]]
        return {
            "status": "already_retracted",
            "session_id": target_sids[0],
            "session_ids": target_sids,
            "event_id": str(getattr(first, "event_id", "") or ""),
        }

    def _apply_message_retraction_overlay(self, session: Session, *, history_page: bool = False) -> Session:
        """Project append-only retractions over the legacy/default JSON read path."""
        store = self._event_store
        if store is None or getattr(store, "enabled", False) is False:
            return session
        from llm_loop.core.message_retraction import (
            HUMAN_TURN_SOURCE_ID_KEY,
            RETRACTED_MARKER,
            project_retracted_metadata,
        )
        from llm_loop.event_log.model import EVENT_MESSAGE_RETRACTED

        if not any(
            message.role == "user" and (message.metadata or {}).get(HUMAN_TURN_SOURCE_ID_KEY)
            for message in session.messages
        ):
            return session  # no loaded user row can be affected by a retraction
        try:
            # Retraction overlay is a high-frequency read-path projection. EventStore
            # already provides an exact bounded replay cache keyed by durable tail seq;
            # bypassing it here forced every SessionStore.load() to JSON-replay the
            # whole event log again, multiplying CPU cost for large Web sessions.
            selective = getattr(store, "read_message_retractions", None)
            if history_page and callable(selective):
                try:
                    events = selective(session.session_id)
                    if not isinstance(events, list):
                        raise TypeError("invalid selective event read")
                except Exception:
                    # A derived read optimization must not suppress the existing
                    # canonical retraction path when it cannot read its source.
                    events = getattr(store, "read_cached", store.read)(session.session_id)
            else:
                events = getattr(store, "read_cached", store.read)(session.session_id)
        except Exception:
            return session
        if not events:
            return session

        changed = False
        for event in events:
            if getattr(event, "type", "") != EVENT_MESSAGE_RETRACTED:
                continue
            payload = getattr(event, "payload", {}) or {}
            source_id = str(payload.get("source_id") or "")
            matches = [
                message
                for message in session.messages
                if message.role == "user"
                and str((message.metadata or {}).get(HUMAN_TURN_SOURCE_ID_KEY) or "") == source_id
            ]
            if not source_id or not matches:
                continue
            for target in matches:
                target.content = RETRACTED_MARKER
                target.metadata = project_retracted_metadata(
                    target.metadata, payload, event_id=str(getattr(event, "event_id", "") or "")
                )
            changed = True
        if changed:
            session.working_state_checkpoint = None
        return session

    def prepare_root(self, sessions_dir: str | Path) -> Path:
        """预创建/验证会话根；失败时不改变当前SessionStore状态。"""
        target = Path(sessions_dir)
        target.mkdir(parents=True, exist_ok=True)
        if not target.is_dir():
            raise OSError(f"会话根不可用: {target}")
        return target

    def activate_prepared_root(self, sessions_dir: str | Path) -> None:
        """激活已准备好的会话根；不执行文件系统I/O。

        EVO-20260920（切换与运行解耦）: 不再清空 run save token / fallback 锁表 /
        pinned locations——运行中 run 的落盘权、进程内互斥与归属锚必须跨根切换
        存续；其最终写路径由 sid pin 指向原归属目录。身份校验缓存仍清空
        （按 pin 的 owner key 重新核对，语义不变）。
        """
        self._dir = Path(sessions_dir)
        self._dir_fs = os.path.abspath(os.fspath(self._dir))
        if not self._identity_root_pinned:
            self._identity_root = self._dir
            self._identity_root_fs = self._dir_fs
            self._identity_dir_fs = os.path.join(self._identity_root_fs, ".identity")
        with self._identity_cache_guard:
            self._identity_verified.clear()

    def set_root(self, sessions_dir: str | Path) -> None:
        """切换会话根目录；先准备成功再原子更新内存根。"""
        target = self.prepare_root(sessions_dir)
        self.activate_prepared_root(target)

    @property
    def identity_root(self) -> Path:
        """跨workspace session_id 全局归属根（Event/Archive共享键空间）。"""
        return self._identity_root

    def _identity_owner_key(self) -> str:
        base = os.path.realpath(self._identity_root_fs)
        current = os.path.realpath(self._dir_fs)
        try:
            if os.path.commonpath((base, current)) != base:
                raise ValueError("session root outside identity root")
            rel = os.path.relpath(current, base)
        except ValueError as exc:
            raise SessionIdConflictError(
                f"当前会话根 {current} 越出 identity_root {base}，拒绝声明 session_id"
            ) from exc
        return "." if rel == "." else rel.replace(os.sep, "/")

    def _identity_path(self, session_id: str) -> str:
        session_id = _validate_session_id(session_id)
        return os.path.join(self._identity_dir_fs, f"{session_id}.json")

    def _identity_owner_for_background_read(self, session_id: str) -> str:
        """Resolve the durable workspace owner without adopting it as current.

        This is intentionally narrower than the ordinary load path. Ordinary
        callers keep workspace isolation and therefore compare the durable
        owner with the current root. The dedicated global Learning consumer,
        however, drains one journal spanning all workspaces and must be able
        to read the source session from its already-established owner partition.

        The resolver never reassigns an existing id. Legacy single-owner
        sessions receive the same durable owner tombstone that ordinary
        identity verification would create; ambiguous/deleted/history-only
        identities still fail closed.
        """
        session_id = _validate_session_id(session_id)
        with self._identity_lock(session_id):
            owner_path = self._identity_path(session_id)
            if os.path.exists(owner_path):
                try:
                    with open(owner_path, encoding="utf-8") as f:
                        record = json.load(f)
                    owner = str(record["owner"])
                except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 的全局归属记录损坏，拒绝后台读取"
                    ) from exc
                if record.get("deleted_at"):
                    raise SessionDeletedError(
                        f"session_id {session_id} 已删除且不可后台读取"
                    )
                return owner

            owners = self._legacy_identity_owners(session_id)
            if len(owners) > 1:
                raise SessionIdConflictError(
                    f"session_id {session_id} 已存在于多个历史工作区，拒绝后台读取"
                )
            if not owners:
                if self._identity_history_in_use(session_id):
                    raise SessionIdConflictError(
                        f"session_id {session_id} 存在历史Event/Archive但workspace归属不可确定"
                    )
                raise SessionIdConflictError(
                    f"session_id {session_id} 无可验证的workspace归属，拒绝后台读取"
                )
            owner = owners[0]
            self._durable_replace_text(
                owner_path,
                json.dumps({"owner": owner, "claimed_at": _now()}, ensure_ascii=False),
            )
            return owner

    def _identity_owner_root(self, owner: str) -> Path:
        """Map one durable owner key to a contained sessions partition."""
        base = os.path.realpath(self._identity_root_fs)
        if owner == ".":
            target = base
        else:
            if not owner or os.path.isabs(owner):
                raise SessionIdConflictError(
                    f"非法workspace owner key，拒绝后台读取: {owner!r}"
                )
            target = os.path.realpath(os.path.join(base, owner.replace("/", os.sep)))
        try:
            if os.path.commonpath((base, target)) != base:
                raise ValueError("owner root outside identity root")
        except ValueError as exc:
            raise SessionIdConflictError(
                f"workspace owner越出identity_root，拒绝后台读取: {owner!r}"
            ) from exc
        root = Path(target)
        if not root.is_dir():
            raise SessionIdConflictError(
                f"workspace owner分区不存在，拒绝后台读取: {owner!r}"
            )
        return root

    def load_from_identity_owner(self, session_id: str) -> Session:
        """Privileged read for the global background Learning consumer.

        The current SessionStore root is never switched. Instead a short-lived
        reader is bound to the durable identity owner and reuses the same
        global identity/event contracts. This keeps normal cross-workspace
        load fail-closed while allowing an already-authorized durable Learning
        job to read the session that originally produced it.
        """
        session_id = _validate_session_id(session_id)
        owner = self._identity_owner_for_background_read(session_id)
        owner_root = self._identity_owner_root(owner)
        json_exists = (owner_root / f"{session_id}.json").is_file()
        event_exists = bool(
            self._event_store is not None
            and getattr(self._event_store, "enabled", False)
            and self._event_store.exists(session_id)
        )
        if not json_exists and not (
            self._read_path_source == "event_log" and event_exists
        ):
            raise SessionIdConflictError(
                f"session_id {session_id} 的owner分区无可读取源会话"
            )
        owner_store = SessionStore(
            owner_root,
            event_store=self._event_store,
            read_path_source=self._read_path_source,
            identity_root=self._identity_root,
            identity_history_exists_fn=self._identity_history_exists_fn,
            leak_data_dir=self._leak_data_dir,
        )
        return owner_store.load(session_id)

    def global_presence_state(self, session_id: str) -> str:
        """Return cross-workspace lifecycle presence without changing ownership.

        Values are deliberately conservative for destructive callers:

        - present: a readable session exists in some durable workspace owner;
        - deleted: the global identity tombstone explicitly records deletion;
        - reserved: no readable session is proven, but global history still
          occupies the id, so destructive sidecar GC must fail closed;
        - missing: no session owner, tombstone, or durable history is known.

        Unlike load_from_identity_owner(), this probe never creates an owner
        claim for a legacy session. It may create/use the stable identity lock
        file, but does not rewrite ownership metadata.
        """

        session_id = _validate_session_id(session_id)
        with self._identity_lock(session_id):
            owner_path = self._identity_path(session_id)
            if os.path.exists(owner_path):
                try:
                    with open(owner_path, encoding="utf-8") as f:
                        record = json.load(f)
                    owner = str(record["owner"])
                except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 的全局归属记录损坏，拒绝生命周期判断"
                    ) from exc
                if record.get("deleted_at"):
                    return "deleted"
                owner_root = self._identity_owner_root(owner)
                if (owner_root / f"{session_id}.json").is_file():
                    return "present"
                if self._identity_history_in_use(session_id):
                    return "reserved"
                raise SessionIdConflictError(
                    f"session_id {session_id} 有owner但无可读取会话或历史，拒绝生命周期判断"
                )

            owners = self._legacy_identity_owners(session_id)
            if len(owners) > 1:
                raise SessionIdConflictError(
                    f"session_id {session_id} 已存在于多个历史工作区，拒绝生命周期判断"
                )
            if owners:
                return "present"
            if self._identity_history_in_use(session_id):
                return "reserved"
            return "missing"

    def _identity_history_in_use(self, session_id: str) -> bool:
        """无session JSON时检查全局Event/Archive历史是否已占用该sid；探针异常fail-closed。"""
        try:
            if self._event_store is not None and self._event_store.exists(session_id):
                return True
            if self._identity_history_exists_fn is not None:
                return bool(self._identity_history_exists_fn(session_id))
            return False
        except Exception as exc:  # noqa: BLE001 — 无法证明未使用时禁止重新claim
            raise SessionIdConflictError(
                f"无法验证 session_id {session_id} 的历史全局占用，拒绝重新分配"
            ) from exc

    def _legacy_identity_owners(self, session_id: str) -> list[str]:
        """首次引入owner tombstone时从现有session JSON推断历史归属。"""
        session_id = _validate_session_id(session_id)
        base = os.path.realpath(self._identity_root_fs)
        owners: list[str] = []
        base_file = os.path.join(base, f"{session_id}.json")
        if os.path.isfile(base_file):
            owners.append(".")
        try:
            children = list(os.scandir(base))
        except OSError as exc:
            raise SessionIdConflictError(f"无法扫描session_id全局归属: {exc}") from exc
        for child in children:
            if child.name == ".identity":
                continue
            try:
                resolved = os.path.realpath(child.path)
                if os.path.commonpath((base, resolved)) != base:
                    continue
            except (OSError, ValueError):
                continue
            if not os.path.isdir(resolved):
                continue
            if os.path.isfile(os.path.join(resolved, f"{session_id}.json")):
                owners.append(os.path.relpath(resolved, base).replace(os.sep, "/"))
        return sorted(set(owners))

    @contextmanager
    def _identity_lock(self, session_id: str) -> Iterator[None]:
        """跨workspace/跨进程稳定per-sid锁；owner claim不可fail-open。"""
        session_id = _validate_session_id(session_id)
        try:
            os.makedirs(self._identity_dir_fs, exist_ok=True)
        except OSError as exc:
            raise SessionIdConflictError(f"session_id归属锁目录不可用: {exc}") from exc
        lock_path = os.path.join(self._identity_dir_fs, f"{session_id}.lock")
        try:
            import fcntl
        except ImportError:
            key = f"{self._identity_root.resolve()}::{session_id}"
            with _IDENTITY_FALLBACK_GUARD:
                lock = _IDENTITY_FALLBACK_LOCKS.setdefault(key, threading.Lock())
            with lock:
                yield
            return
        lock_file = None
        try:
            lock_file = open(  # noqa: SIM115 - lock spans generator yield; closed in finally
                lock_path, "a", encoding="utf-8"
            )
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            if lock_file is not None:
                lock_file.close()
            raise SessionIdConflictError(f"session_id全局归属锁不可用: {exc}") from exc

        try:
            yield
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                logger.warning("session_id全局归属锁释放失败: %s", lock_path, exc_info=True)
            finally:
                lock_file.close()

    def _durable_replace_text(self, path: str | os.PathLike[str], content: str) -> None:
        """durable原子替换：文件fsync + rename + 父目录fsync；任一步失败均向上抛。"""
        path_fs = os.fspath(path)
        parent = os.path.dirname(path_fs) or "."
        name = os.path.basename(path_fs)
        tmp = os.path.join(parent, f".{name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        dir_fd: int | None = None
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path_fs)
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            try:
                dir_fd = os.open(parent, flags)
                os.fsync(dir_fd)
            except OSError as exc:
                # 目录fsync并非所有平台/文件系统可用；文件本体已fsync+replace，
                # 此处只降级崩溃耐久性，不能让明确支持的非POSIX fallback完全不可用。
                logger.warning(
                    "durable replace父目录fsync不可用（写入已完成，耐久性降级）: %s: %s",
                    parent,
                    exc,
                )
        finally:
            if dir_fd is not None:
                os.close(dir_fd)
            with suppress(OSError):
                os.unlink(tmp)

    def _check_identity_read(self, session_id: str) -> None:
        """只读验证现有全局归属；不存在于任何workspace的sid不得因读取被claim。"""
        session_id = _validate_session_id(session_id)
        if self._identity_was_verified(session_id):
            return
        with self._identity_lock(session_id):
            owner_path = self._identity_path(session_id)
            current_owner = self._identity_owner_key_for(session_id)
            if os.path.exists(owner_path):
                try:
                    with open(owner_path, encoding="utf-8") as f:
                        record = json.load(f)
                    owner = str(record["owner"])
                except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 的全局归属记录损坏，拒绝猜测"
                    ) from exc
                if record.get("deleted_at"):
                    raise SessionDeletedError(
                        f"session_id {session_id} 已删除且不可恢复/复用"
                    )
                if owner != current_owner:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 已被其他工作区占用（owner={owner}）"
                    )
                self._remember_identity_verified(session_id)
                return

            owners = self._legacy_identity_owners(session_id)
            if len(owners) > 1:
                raise SessionIdConflictError(
                    f"session_id {session_id} 已存在于多个历史工作区，拒绝继续读取"
                )
            if not owners:
                if self._identity_history_in_use(session_id):
                    raise SessionIdConflictError(
                        f"session_id {session_id} 存在历史Event/Archive但workspace归属不可确定"
                    )
                return  # 纯读取全局未使用sid：不claim，不产生owner副作用

            owner = owners[0]
            self._durable_replace_text(
                owner_path,
                json.dumps({"owner": owner, "claimed_at": _now()}, ensure_ascii=False),
            )
            if owner != current_owner:
                raise SessionIdConflictError(
                    f"session_id {session_id} 已被其他工作区占用（owner={owner}）"
                )
            self._remember_identity_verified(session_id)

    def _ensure_identity_owner(self, session_id: str, *, allow_deleted: bool = False) -> None:
        """声明/验证session_id的稳定workspace归属；删除session也不释放全局ID。"""
        session_id = _validate_session_id(session_id)
        if self._identity_was_verified(session_id):
            return
        with self._identity_lock(session_id):
            owner_path = self._identity_path(session_id)
            current_owner = self._identity_owner_key_for(session_id)
            if os.path.exists(owner_path):
                try:
                    with open(owner_path, encoding="utf-8") as f:
                        record = json.load(f)
                    owner = str(record["owner"])
                except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 的全局归属记录损坏，拒绝猜测"
                    ) from exc
                if record.get("deleted_at"):
                    if allow_deleted and owner == current_owner:
                        self._forget_identity_verified(session_id)
                        return
                    raise SessionDeletedError(
                        f"session_id {session_id} 已删除且不可恢复/复用"
                    )
                if owner != current_owner:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 已被其他工作区占用（owner={owner}）"
                    )
            else:
                owners = self._legacy_identity_owners(session_id)
                if len(owners) > 1:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 已存在于多个历史工作区，拒绝继续写入"
                    )
                if not owners and self._identity_history_in_use(session_id):
                    raise SessionIdConflictError(
                        f"session_id {session_id} 存在历史Event/Archive但workspace归属不可确定"
                    )
                owner = owners[0] if owners else current_owner
                self._durable_replace_text(
                    owner_path,
                    json.dumps({"owner": owner, "claimed_at": _now()}, ensure_ascii=False),
                )
                if owner != current_owner:
                    raise SessionIdConflictError(
                        f"session_id {session_id} 已被其他工作区占用（owner={owner}）"
                    )
            self._remember_identity_verified(session_id)

    def _mark_identity_deleted(self, session_id: str) -> None:
        """durable写删除tombstone；幂等，且删除后所有read/save/restore均fail-closed。"""
        session_id = _validate_session_id(session_id)
        self._forget_identity_verified(session_id)
        self._ensure_identity_owner(session_id, allow_deleted=True)
        with self._identity_lock(session_id):
            owner_path = self._identity_path(session_id)
            current_owner = self._identity_owner_key()
            try:
                with open(owner_path, encoding="utf-8") as f:
                    record = json.load(f)
                owner = str(record["owner"])
            except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
                raise SessionIdConflictError(
                    f"session_id {session_id} 的全局归属记录损坏，无法标记删除"
                ) from exc
            if owner != current_owner:
                raise SessionIdConflictError(
                    f"session_id {session_id} 已被其他工作区占用（owner={owner}）"
                )
            if not record.get("deleted_at"):
                record["deleted_at"] = _now()
                self._durable_replace_text(
                    owner_path, json.dumps(record, ensure_ascii=False)
                )
            self._forget_identity_verified(session_id)

    def claim_session_id(self, session_id: str) -> None:
        """显式声明新session的全局ID归属；供fork在写child EventStore前建立不变量。"""
        self._ensure_identity_owner(session_id)

    def restore_payload(
        self, session_id: str, payload: bytes | str, *, overwrite: bool = False
    ) -> None:
        """安全恢复原始session JSON：校验ID、全局claim、管理锁、原子替换。"""
        session_id = _validate_session_id(session_id)
        content = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError("恢复session payload不是合法JSON") from exc
        payload_sid = str(data.get("session_id", session_id))
        if payload_sid != session_id:
            raise ValueError(
                f"恢复session payload id不匹配: {payload_sid!r} != {session_id!r}"
            )
        self._ensure_identity_owner(session_id)
        with self.management_lease(session_id), self._session_lock(session_id):
            p = self._path(session_id)
            if os.path.exists(p) and not overwrite:
                raise FileExistsError(f"正式位置已有会话: {session_id}")
            self._durable_replace_text(p, content)

    # ── P0-4(2026-08-15): 跨进程会话写锁（审计发现 #8 lost update 修复）──
    # Web 与飞书为独立进程共享同一 data/ 目录；load→modify→save 全程加 flock
    # （锁文件 <sid>.lock，对齐 EventStore 跨进程原子写约定）。锁文件不参与
    # 会话列表（list_sessions glob *.json 不匹配），delete 时一并清理。
    @contextmanager
    def _session_lock(self, session_id: str) -> Iterator[None]:
        """per-session 跨进程写锁（flock LOCK_EX；非 POSIX 回退进程内锁）.

        注意不可重入：同一线程对同一 sid 嵌套 acquire 会自死锁（flock 按
        打开文件描述符互斥）。持锁路径内部必须走 ``_save_locked``。
        """
        session_id = _validate_session_id(session_id)
        lock_path = os.path.join(self._session_dir_fs(session_id), f"{session_id}.lock")
        try:
            import fcntl
        except ImportError:
            with self._fallback_locks_guard:
                lk = self._fallback_locks.setdefault(session_id, threading.Lock())
            with lk:
                yield
            return
        lock_file = None
        try:
            lock_file = open(  # noqa: SIM115 - lock spans generator yield; closed in finally
                lock_path, "a", encoding="utf-8"
            )
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            if lock_file is not None:
                lock_file.close()
            # 锁文件不可写：如实记录后放行（不阻断主链路；并发保护降级）。
            logger.warning("会话锁不可用（fail-open，并发保护降级）: %s: %s", lock_path, exc)
            yield
            return
        try:
            yield
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                logger.warning("会话锁释放失败: %s", lock_path, exc_info=True)
            finally:
                lock_file.close()

    @contextmanager
    def run_lease(self, session_id: str) -> Iterator[bool]:
        """同会话 whole-run 跨进程非阻塞 lease（``<sid>.run.lock``）.

        与 ``_session_lock`` 使用独立锁文件：run 内部会多次 save/append 事件，若复用
        不可重入的写锁会自死锁。返回 True 表示本进程取得整轮所有权；False 表示
        已被其他进程占用或锁设施不可用。数据完整性优先，后者 fail-closed，调用方
        应映射为 session_busy 而不是无锁继续造成 last-writer-wins。
        """
        session_id = _validate_session_id(session_id)
        # EVO-20260920: 准入即 pin（set-if-absent）——本轮所有锁/读写/身份校验
        # 都锚定取得 lease 时的归属目录，此后工作区根切换不影响本 run。
        self._pin_session_location(session_id, overwrite=False)
        lock_path = os.path.join(self._session_dir_fs(session_id), f"{session_id}.run.lock")
        try:
            import fcntl
        except ImportError:
            with self._fallback_locks_guard:
                gate = self._fallback_run_gates.setdefault(session_id, _FallbackRunGate())
            if not gate.acquire_exclusive():
                yield False
                return
            try:
                yield True
            finally:
                gate.release_exclusive()
            return

        try:
            with open(lock_path, "a", encoding="utf-8") as f:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN):
                        logger.warning("会话整轮锁获取失败（fail-closed）: %s: %s", lock_path, exc)
                    yield False
                    return
                try:
                    yield True
                finally:
                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                    except OSError as exc:
                        logger.warning("会话整轮锁释放失败: %s: %s", lock_path, exc)
        except OSError as exc:
            logger.warning("会话整轮锁文件不可用（fail-closed）: %s: %s", lock_path, exc)
            yield False

    @contextmanager
    def run_owned_session(self, session_id: str) -> Iterator[Session | None]:
        """Acquire whole-run ownership and yield one save-authorized Session snapshot.

        This is the public lifecycle facade for executors that need the same durability
        contract as ``LoopEngine`` without reaching into the opaque save-token internals.
        ``None`` means ownership could not be acquired; callers must not execute work
        without the lease. The token is process-local and is never serialized.
        """
        session_id = _validate_session_id(session_id)
        with self.run_lease(session_id) as acquired:
            if not acquired:
                yield None
                return
            token = self._activate_run_save_token(session_id)
            try:
                session = self.load(session_id)
                self._bind_run_save_token(session, token)
                yield session
            finally:
                self._deactivate_run_save_token(session_id, token)

    def _activate_run_save_token(self, session_id: str, *, run_generation: str = "") -> object:
        """为已取得 whole-run lease 的本轮创建 opaque save token。"""
        token = object()
        with self._run_save_tokens_guard:
            self._run_save_tokens[session_id] = token
            self._run_save_generations[session_id] = str(run_generation or "")
        return token

    def _bind_run_save_token(self, session: Session, token: object) -> None:
        """把 token 绑定到本轮内存 Session；动态属性不参与 dataclass/asdict/to_dict。"""
        session.__dict__["_run_save_token"] = token
        with self._run_save_tokens_guard:
            if self._run_save_tokens.get(session.session_id) is token:
                session.__dict__["_origin_run_generation"] = self._run_save_generations.get(
                    session.session_id, ""
                )

    def _deactivate_run_save_token(self, session_id: str, token: object) -> None:
        """run 结束后仅按 identity 注销，防迟到清理误删下一轮 token。"""
        with self._run_save_tokens_guard:
            if self._run_save_tokens.get(session_id) is token:
                self._run_save_tokens.pop(session_id, None)
                self._run_save_generations.pop(session_id, None)

    def active_run_generation(self, session_id: str) -> str:
        """Return the exact active run generation for ``session_id`` or empty when inactive."""
        with self._run_save_tokens_guard:
            return str(self._run_save_generations.get(session_id, "") or "")

    @contextmanager
    def run_generation_authority(
        self, session_id: str, run_generation: str
    ) -> Iterator[bool]:
        """Fence one short mutation commit window to an exact active run generation.

        The guard is process-local capability state, not semantic task authority. Holding
        it across the physical commit prevents this process from deactivating G1 or
        activating G2 between the exact-generation check and the mutation. Cross-process
        runs are already serialized by the whole-run ``<sid>.run.lock``; after this
        process releases G1 its local generation map is empty, so a stale worker fails
        closed even if G2 starts elsewhere.
        """
        sid = _validate_session_id(session_id)
        generation = str(run_generation or "")
        if not generation:
            yield False
            return
        with self._run_save_tokens_guard:
            if str(self._run_save_generations.get(sid, "") or "") != generation:
                yield False
                return
            yield True

    def _is_run_owned_session(self, session: Session) -> bool:
        token = getattr(session, "_run_save_token", None)
        if token is None:
            return False
        with self._run_save_tokens_guard:
            return self._run_save_tokens.get(session.session_id) is token

    @contextmanager
    def management_lease(self, session_id: str) -> Iterator[None]:
        """run 外管理事务共享门；多个管理写可并存，由 `_session_lock` 串行实际 RMW。

        POSIX 用 `<sid>.run.lock` 的 `LOCK_SH|LOCK_NB`：任一 whole-run 独占锁存在时
        立即报 busy；管理事务之间共享该门，因此不会把正常 append/rename 并发误判为
        run busy。真正 load→modify→write 仍由 `<sid>.lock` 的排他锁保证顺序一致。
        """
        session_id = _validate_session_id(session_id)
        lock_path = os.path.join(self._session_dir_fs(session_id), f"{session_id}.run.lock")
        try:
            import fcntl
        except ImportError:
            with self._fallback_locks_guard:
                gate = self._fallback_run_gates.setdefault(session_id, _FallbackRunGate())
            if not gate.acquire_shared():
                raise SessionMutationBusyError(
                    f"会话 {session_id} 正在运行，管理操作已拒绝；请在本轮结束后重试"
                ) from None
            try:
                yield
            finally:
                gate.release_shared()
            return

        try:
            with open(lock_path, "a", encoding="utf-8") as f:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN):
                        logger.warning("会话管理门获取失败（fail-closed）: %s: %s", lock_path, exc)
                    raise SessionMutationBusyError(
                        f"会话 {session_id} 正在运行，管理操作已拒绝；请在本轮结束后重试"
                    ) from exc
                try:
                    yield
                finally:
                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                    except OSError as exc:
                        logger.warning("会话管理门释放失败: %s: %s", lock_path, exc)
        except SessionMutationBusyError:
            raise
        except OSError as exc:
            logger.warning("会话管理门锁文件不可用（fail-closed）: %s: %s", lock_path, exc)
            raise SessionMutationBusyError(
                f"会话 {session_id} 的并发保护不可用，管理操作已拒绝；请稍后重试"
            ) from exc

    @contextmanager
    def _shared_file_lock(self, name: str) -> Iterator[None]:
        """data/ 根级共享文件锁（如 shared_current_session；语义同 _session_lock）.

        ASSESS-20261008 BUG-01 修复契约:
        - 整个上下文只 yield 一次——加锁失败路径提前 yield 后 return，
          不再让 except 包住主体导致二次 yield（contextlib 生成器协议）;
        - 业务异常（含 OSError/ValueError）原样传播: 锁已取得时主体的异常
          不被加锁 fallback 捕获，也不被误标为"锁不可用";
        - 三个失败阶段分开归因: open/flock 失败 → fail-open（既有契约）+
          锁日志; 主体异常 → 传播; unlock 失败 → 清理阶段日志，不覆盖
          传播中的业务异常（文件关闭时内核释放锁）。
        """
        lock_path = self._dir.parent / f"{name}.lock"
        try:
            import fcntl
        except ImportError:
            with self._fallback_locks_guard:
                lk = self._fallback_locks.setdefault(name, threading.Lock())
            with lk:
                yield
            return
        try:
            f = open(lock_path, "a", encoding="utf-8")  # noqa: SIM115 — 有意分离 open 失败与主体异常阶段
        except OSError as exc:
            logger.warning("共享文件锁不可用（fail-open）: %s: %s", lock_path, exc)
            yield
            return
        with f:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            except OSError as exc:
                logger.warning("共享文件锁不可用（fail-open）: %s: %s", lock_path, exc)
                yield
                return
            try:
                yield
            finally:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError as exc:
                    # 清理阶段故障: 单独归因; 不覆盖传播中的业务异常
                    # （with f 关闭文件时内核会释放该锁）。
                    logger.warning(
                        "共享文件锁释放失败（关闭时释放）: %s: %s", lock_path, exc
                    )

    def _event_append(self, session_id: str, event_type: str, payload: dict) -> None:
        """D1 事件写入（fail-open：未注入/禁用/异常均如实记录，不抛穿调用方）."""
        store = self._event_store
        if store is None or getattr(store, "enabled", False) is False:
            return
        try:
            store.append(session_id, event_type, payload)
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("事件写入失败（fail-open）: %s", exc)

    def _event_backfill(self, session: Session) -> None:
        """save 兜底（防御层）: 对比已落事件数与消息长度，缺失消息事件才补（tasks §7.3）.

        主事件路径在 engine 落库点；本兜底防御引擎遗漏点/手动改会话，
        保证事件日志与 session 最终一致（缺什么补什么，零重复开销）。
        - 事件日志不存在 → 生成 session.created + 全部消息事件
        - 已存在但消息事件数 < 消息长度（如迁移后引擎继续追加）→ 补缺失 index 的消息事件
        """
        store = self._event_store
        if store is None or getattr(store, "enabled", False) is False:
            return
        try:
            if not store.exists(session.session_id):
                payload = {k: getattr(session, k, None) for k in _EVENT_TOP_FIELDS}
                payload["version"] = session.to_dict().get("version", 4)
                store.append(session.session_id, "session.created", copy.deepcopy(payload))
                existing: set[int] = set()
            else:
                # Tool batches save every round. Reuse the exact parsed snapshot:
                # same-store appends extend it; external appends invalidate by seq.
                # Backfill still checks every message and current summary field.
                events = getattr(store, "read_cached", store.read)(session.session_id)
                existing = {
                    e.payload.get("index")
                    for e in events
                    if e.type == "message.appended" and isinstance(e.payload.get("index"), int)
                }
                # version 5 摘要链是在 session.created 之后才产生/增长的。只补消息会让
                # event_log 读路径永远看到空摘要；用已有 meta_changed 事件表达完整当前值。
                from llm_loop.event_log.replay import replay_session

                # Replay projects compaction/retraction into message metadata.
                # Keep the shared cached facts and live messages unchanged while
                # retaining the complete replay semantics (including checkpoint reset).
                replay_events = [
                    dataclasses_replace(
                        e, payload={**e.payload, "metadata": copy.deepcopy(e.payload.get("metadata"))}
                    )
                    if e.type == "message.appended" else e
                    for e in events
                ]
                view = replay_session(replay_events)
                changes = {}
                for field_name in ("fixed_summary", "summary_chain", "working_state_checkpoint"):
                    current = getattr(session, field_name)
                    if field_name == "fixed_summary":
                        fallback = ""
                    elif field_name == "summary_chain":
                        fallback = []
                    else:
                        fallback = None
                    previous = view.get(field_name, fallback)
                    if previous != current:
                        changes[field_name] = {"from": previous, "to": current}
                if changes:
                    store.append(
                        session.session_id,
                        "session.meta_changed",
                        copy.deepcopy({"field": "summary_state", "changes": changes}),
                    )
            for i, m in enumerate(session.messages):
                if i in existing:
                    continue  # 已落库消息事件跳过（零重复）
                store.append(
                    session.session_id,
                    "message.appended",
                    copy.deepcopy(build_message_payload(
                        index=i,
                        role=m.role,
                        content=m.content,
                        source=m.source.value,
                        tool_call_id=m.tool_call_id,
                        status=m.status.value if m.status else None,
                        tool_name=m.tool_name,
                        error_detail=m.error_detail,
                        tool_calls=m.tool_calls,
                        reasoning_content=m.reasoning_content,
                        metadata=m.metadata,
                    )),
                )
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("事件兜底写入失败（fail-open）: %s", exc)

    def create(
        self,
        model_override: str | None = None,
        *,
        parent_id: str | None = None,
        branch_summary: str = "",
        title: str = "",
        model_override_source: str | None = None,
    ) -> str:
        """原子初始化新会话及其来源元数据（如明确授权的轻量交接）。

        model_override: /new·/clear 继承用户所选模型；新建交接会话的 parent_id
        和 branch_summary 在首次 session.created 事件中同时持久化，禁止后补字段
        导致 EventStore replay 丢失来源链。默认参数保持既有 create() 行为。
        model_override_source: model-admin design §5.3 覆盖来源（"user"=真人选择）；
        覆盖为 None 时源一并置空。
        """
        sid = str(uuid.uuid4())
        session = Session(
            session_id=sid, model_override=model_override,
            model_override_source=(model_override_source if model_override else None),
            parent_id=parent_id, branch_summary=branch_summary, title=title,
        )
        # EVO-20260920: 新会话归属锚定当前根；此后根切换不影响该 sid 的路径/身份。
        self._pin_session_location(sid)
        self.save(session)
        return sid

    # ── 跨端共享当前会话（Web/飞书同一上下文）──
    # 工作区管理（2026-08-16）：共享文件按工作区分区（_dir 内），避免跨工作区互踩指针——
    # 否则 web 切工作区后 owner 跨端共享会反复失效/覆盖（各工作区独立"当前会话"）。
    _SHARED_SESSION_FILE = "shared_current_session.json"

    def get_shared_current(self) -> str | None:
        """读跨端共享当前会话（Web/飞书对称复用，fail-open）.

        Returns:
            共享当前 session_id（会话文件有效时）；无共享或会话已删返回 None。
        """
        p = self._dir / self._SHARED_SESSION_FILE
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            sid = str(data.get("current", ""))
            if sid and self.exists(sid):
                return sid
        except (OSError, json.JSONDecodeError, ValueError) as exc:  # fail-open：读共享会话失败视为无
            logger.debug("读共享当前会话失败（fail-open）: %s", exc)
        return None

    def set_shared_current(self, session_id: str) -> None:
        """写跨端共享当前会话（原子写 + P0-4 跨进程文件锁，fail-open 不阻断主链路）."""
        session_id = _validate_session_id(session_id)
        p = self._dir / self._SHARED_SESSION_FILE
        try:
            with self._shared_file_lock("shared_current_session"):
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(
                    json.dumps({"current": session_id, "updated_at": _now()}, ensure_ascii=False),
                    encoding="utf-8",
                )
                tmp.replace(p)
        except OSError:
            pass  # fail-open（共享会话写入失败不阻断 Web/飞书主链路）

    def clear_shared_current(self) -> None:
        """清空跨端共享当前会话指针（原子写 + 跨进程文件锁，fail-open）.

        维护命令（如 archive-stale）归档会话后调用：指针指向已归档会话时清空，
        避免跨端继续把"当前会话"解析到归档态。与 set_shared_current 对称，不校验 sid。
        """
        p = self._dir / self._SHARED_SESSION_FILE
        try:
            with self._shared_file_lock("shared_current_session"):
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(
                    json.dumps({"current": "", "updated_at": _now()}, ensure_ascii=False),
                    encoding="utf-8",
                )
                tmp.replace(p)
        except OSError:
            pass  # fail-open（指针清空失败不阻断归档主链路）

    def _path(self, session_id: str) -> str:
        session_id = _validate_session_id(session_id)
        return os.path.join(self._session_dir_fs(session_id), f"{session_id}.json")

    def save(self, session: Session) -> None:
        """保存会话；本轮显式 run-owned 快照复用独占 lease，其余写先取管理门。

        ASGI/生成器可能跨 ``contextvars.Context`` 驱动，因此不能用
        ``current_session_id`` 判断“是否 run 内”。LoopEngine 在取得 whole-run lease 后
        为本轮 load 出来的 Session 绑定 opaque token；只有该对象且 token 仍 active 时
        才可绕过 management shared gate。外部重新 load 的 Session 没有 token，仍会
        fail-fast，避免长 run 最终 save 覆盖并发管理写。
        """
        self._ensure_identity_owner(session.session_id)
        run_token = getattr(session, "_run_save_token", None)
        if run_token is not None:
            if self._is_run_owned_session(session):
                with self._session_lock(session.session_id):
                    self._save_locked(session)
                return
            origin_generation = str(getattr(session, "_origin_run_generation", "") or "")
            raise SessionMutationBusyError(
                "stale run ownership expired; run-owned Session snapshot cannot regain "
                f"management save authority (session={session.session_id}, "
                f"origin_run_generation={origin_generation or 'unknown'})"
            )

        with self.management_lease(session.session_id), self._session_lock(session.session_id):
            self._save_locked(session)

    def _save_locked(self, session: Session) -> None:
        """save 的持锁内层（调用方必须已持有 _session_lock，否则并发保护不成立）."""
        # 读缓存失效：写后即便 mtime_ns 粒度极端同值也不喂陈旧对象。
        with self._session_json_cache_lock:
            self._session_json_cache.pop(session.session_id, None)
        checkpoint = session.working_state_checkpoint
        if isinstance(checkpoint, dict):
            boundary = checkpoint.get("boundary_message_count")
            try:
                boundary_count = int(boundary) if isinstance(boundary, int | str) else -1
            except ValueError:
                boundary_count = -1
            if boundary_count != len(session.messages):
                # S1 checkpoint is valid only for the exact transcript snapshot on
                # which selection occurred. Any later user/model/tool message makes
                # it mechanically stale; clear rather than carrying hidden old state.
                session.working_state_checkpoint = None
        session.updated_at = _now()
        if not session.title:
            first_real = first_real_user_content(session.messages)
            if first_real:
                session.title = _make_title(first_real)
        # 原子写（tmp+rename）：Web/飞书跨进程共享会话时防半写损坏/交错覆盖
        p = self._path(session.session_id)
        data = session.to_dict()
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        meta = _session_meta_from_disk_json(data, session.session_id)
        del data
        published_key = None
        try:
            tmp = os.path.splitext(p)[0] + ".tmp"
            with open(tmp, "wb") as f:
                f.write(payload)
                f.flush()
                written = os.fstat(f.fileno())
            os.replace(tmp, p)
        except OSError as exc:
            # P0-4: 原子写失败回退直写（持锁内，无并发写者撕裂面；读者仍有瞬时窗口，
            # 如实 warning 不再静默——该路径现实不可达，仅跨设备 rename 等极端场景）
            logger.warning("会话原子写失败，回退直写（fail-open）: %s: %s", p, exc)
            with open(p, "wb") as f:
                f.write(payload)
        else:
            # Rename may change ctime; bind the actual published inode. A
            # failed stat must not trigger the canonical write fallback.
            with suppress(OSError):
                published = os.stat(p)
                if (written.st_dev, written.st_ino, written.st_size, written.st_mtime_ns) == (
                    published.st_dev, published.st_ino, published.st_size, published.st_mtime_ns
                ):
                    published_key = session_page_index.source_key(published)
        if published_key is not None:
            # Warm only the existing display/parent metadata cache, not ingress
            # authorization (get_meta retains its canonical overlay path).
            with _SESSION_META_CACHE_LOCK:
                _SESSION_META_CACHE[p] = (published_key, meta, True)
                _SESSION_META_CACHE.move_to_end(p)
                while len(_SESSION_META_CACHE) > _SESSION_META_CACHE_MAX:
                    _SESSION_META_CACHE.popitem(last=False)
            session_page_index.publish_display_meta(p, meta.to_dict(), published_key)
            if session_page_index.eligible(len(session.messages), published_key[1]):
                if len(payload) == published_key[1]:
                    session_page_index.publish_index(p, payload, len(session.messages), published_key)
            else:
                with suppress(OSError):
                    os.unlink(session_page_index.index_path(p))
        del payload
        # D1 兜底（防御层）: 事件日志缺失时生成 session.created + 消息事件（fail-open）
        self._event_backfill(session)

    def rename(self, session_id: str, new_title: str) -> bool:
        """重命名会话标题；运行中会话 fail-fast，避免被 run 末旧快照覆盖。"""
        title = (new_title or "").strip()
        if not title or not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                old_title = session.title
                session.title = title
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {"field": "title", "changes": {"title": {"from": old_title, "to": title}}},
            )
        return True

    def load(self, session_id: str) -> Session:
        """加载会话；不存在则返回新会话（fail-open 恢复）.

        D1 后续批次 2：按 ``read_path_source`` 分派——
        ``session_json``（默认）读 session JSON（零回归）；
        ``event_log`` 从事件日志 replay 重建（退役后切换），replay 异常 fail-open 回退。
        """
        session_id = _validate_session_id(session_id)
        # EVO-20260920: 物化即 pin——本次 load 的文件即归属目录（run_lease 已先行
        # set-if-absent pin，正常路径二者一致；此处的 overwrite 兼容同 sid 在
        # 不同根先后被物化的罕见场景）。
        self._pin_session_location(session_id)
        self._check_identity_read(session_id)
        if self._read_path_source == "event_log" and self._event_store is not None:
            session = self._load_from_event_log(session_id)
            if session is not None:
                return session
            logger.warning(
                "event_log 读路径 replay 失败，回退 session JSON（fail-open）: %s",
                session_id,
            )
        return self._apply_message_retraction_overlay(self._load_from_json(session_id))

    def load_history_page(self, session_id: str, limit: int, offset: int) -> tuple[list[Message], int] | None:
        """Optional indexed page; normal load remains the authority/fallback."""
        if self._read_path_source != "session_json":
            return None
        session_id = _validate_session_id(session_id)
        self._pin_session_location(session_id)
        self._check_identity_read(session_id)
        result = session_page_index.read_page(self._path(session_id), limit, offset)
        if result is None:
            return None
        rows, total = result
        try:
            messages = [_message_from_dict(row) for row in rows]
        except (KeyError, ValueError, TypeError):
            return None
        page = self._apply_message_retraction_overlay(Session(session_id=session_id, messages=messages), history_page=True)
        return page.messages, total

    def rebuild_history_index(self, session_id: str) -> bool:
        """Bounded explicit maintenance; does not rewrite the canonical source."""
        if self._read_path_source != "session_json":
            return False
        session_id = _validate_session_id(session_id)
        self._pin_session_location(session_id)
        self._check_identity_read(session_id)
        with self.management_lease(session_id), self._session_lock(session_id):
            return session_page_index.rebuild_index(self._path(session_id), session_id, _message_from_dict)

    def rebuild_display_meta(self, session_id: str) -> bool:
        """Explicit bounded legacy backfill, never called from a Web request."""
        session_id = _validate_session_id(session_id)
        self._pin_session_location(session_id)
        self._check_identity_read(session_id)
        with self.management_lease(session_id), self._session_lock(session_id):
            path = self._path(session_id)
            try:
                with open(path, "rb") as source:
                    key = session_page_index.source_key(os.fstat(source.fileno()))
                    if key[1] > 128 * 1024 * 1024:
                        return False
                    raw = source.read(key[1] + 1)
                    if len(raw) != key[1] or session_page_index.source_key(os.fstat(source.fileno())) != key:
                        return False
                data = json.loads(raw)
                if not isinstance(data, dict) or data.get("session_id", session_id) != session_id:
                    return False
                meta = _session_meta_from_disk_json(data, session_id)
                return session_page_index.publish_display_meta(path, meta.to_dict(), key)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                return False

    def rebuild_history_views_batch(self, session_ids: list[str], *, max_source_bytes: int = 64 * 1024 * 1024) -> list[dict]:
        """Explicit maintenance of at most eight legacy sessions, one parse each.

        No directory scan, no Web request hook, no canonical writes. The total
        source read budget is charged even when parsing or publishing fails.
        Existing management leases reject active Runs rather than waiting for them.
        """
        if self._read_path_source != "session_json":
            raise ValueError("history view maintenance requires session_json")
        if not 1 <= len(session_ids) <= 8 or not 1 <= max_source_bytes <= 128 * 1024 * 1024:
            raise ValueError("history view maintenance budget exceeded")
        ids = list(dict.fromkeys(_validate_session_id(sid) for sid in session_ids))
        remaining = max_source_bytes
        results = []
        for sid in ids:
            result = {"session_id": sid, "status": "failed", "source_bytes": 0,
                      "display_meta": False, "history_index": False}
            results.append(result)
            if remaining <= 0:
                result["status"] = "budget_exhausted"
                continue
            if not self.exists(sid):
                result["status"] = "missing"
                continue
            try:
                self._pin_session_location(sid)
                self._check_identity_read(sid)
                with self.management_lease(sid), self._session_lock(sid):
                    path = self._path(sid)
                    with open(path, "rb") as source:
                        key = session_page_index.source_key(os.fstat(source.fileno()))
                        if key[1] > remaining:
                            result["status"] = "budget_exhausted"
                            continue
                        # Reserve the entire read before I/O, including failures.
                        remaining -= key[1]
                        result["source_bytes"] = key[1]
                        raw = source.read(key[1])
                        if len(raw) != key[1] or session_page_index.source_key(os.fstat(source.fileno())) != key:
                            result["status"] = "source_changed"
                            continue
                    data = json.loads(raw)
                    if not isinstance(data, dict) or data.get("session_id", sid) != sid or not isinstance(data.get("messages"), list):
                        continue
                    rows = data["messages"]
                    meta = _session_meta_from_disk_json(data, sid)
                    result["display_meta"] = session_page_index.publish_display_meta(path, meta.to_dict(), key)
                    if session_page_index.eligible(len(rows), key[1]):
                        for row in rows:
                            if not isinstance(row, dict):
                                raise ValueError("invalid message row")
                            _message_from_dict(row)
                        result["history_index"] = session_page_index.publish_index(path, raw, len(rows), key)
                        result["status"] = "rebuilt" if result["display_meta"] and result["history_index"] else "partial"
                    else:
                        result["status"] = "metadata_only" if result["display_meta"] else "failed"
            except SessionMutationBusyError:
                result["status"] = "busy"
            except SessionIdConflictError:
                result["status"] = "identity_conflict"
            except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
                pass
        return results

    def _load_from_event_log(self, session_id: str) -> Session | None:
        """从事件日志 replay 重建 Session（失败返回 None，由调用方回退）."""
        store = self._event_store
        if store is None or getattr(store, "enabled", False) is False:
            return None
        try:
            if not store.exists(session_id):
                return None
            events = store.read(session_id)
            if not events:
                return None
            from llm_loop.event_log.replay import replay_session

            view = replay_session(events)
            if not view or view.get("exists") is False:
                return None
            messages = [
                _message_from_dict(m) for m in view.get("messages", [])
            ]
            return Session(
                session_id=view.get("session_id", session_id),
                messages=messages,
                created_at=view.get("created_at", _now()),
                title=view.get("title", ""),
                updated_at=view.get("updated_at", _now()),
                status=view.get("status", _ACTIVE),
                parent_id=view.get("parent_id"),
                branch_id=view.get("branch_id", ""),
                branch_summary=view.get("branch_summary", ""),
                model_override=view.get("model_override"),
                model_override_source=view.get("model_override_source"),
                pinned=bool(view.get("pinned", False)),
                channel=view.get("channel", "web"),
                # 2026-08-21 (追加式压缩, version 5): 摘要链缺省向后兼容
                fixed_summary=view.get("fixed_summary", ""),
                summary_chain=list(view.get("summary_chain") or []),
                working_state_checkpoint=(
                    dict(view["working_state_checkpoint"])
                    if isinstance(view.get("working_state_checkpoint"), dict)
                    else None
                ),
            )
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("event_log replay 重建异常（fail-open）: %s: %s", session_id, exc)
            return None

    _SESSION_JSON_CACHE_LIMIT = 8
    # Bound retained source weight as well as entry count. JSON bytes are a
    # deterministic proxy for parsed object cost, not a hard RSS limit.
    _SESSION_JSON_CACHE_SOURCE_BYTES_LIMIT = 64 * 1024 * 1024

    def _copy_session_shell(self, session: Session) -> Session:
        """缓存命中的返回形态：新 Session 壳 + 新 messages 列表（引用共享）.

        结构变更（追加/替换消息）互不可见；Message 对象按不可变约定共享
        （本库消息以替换而非原地修改为约定——与既有 engine 流一致）。
        """
        return dataclasses_replace(session, messages=list(session.messages))

    @staticmethod
    def _json_cache_key(st: os.stat_result) -> tuple[int, int, int, int, int]:
        # Keep source bytes at index 1 for the weight budget. Include file
        # identity so an atomic replacement preserving size/mtime cannot hit.
        return st.st_mtime_ns, st.st_size, st.st_dev, st.st_ino, st.st_ctime_ns

    def _load_from_json(self, session_id: str) -> Session:
        """从 session JSON 加载会话（2026-09-23 起 (mtime,size) 键控读缓存）."""
        p = self._path(session_id)
        try:
            st = os.stat(p)
        except OSError:
            with self._session_json_cache_lock:
                self._session_json_cache.pop(session_id, None)
            return Session(session_id=session_id)
        fkey = self._json_cache_key(st)
        with self._session_json_cache_lock:
            cached = self._session_json_cache.get(session_id)
            if cached is not None and cached[0] == fkey:
                self._session_json_cache.move_to_end(session_id)
            else:
                self._session_json_cache.pop(session_id, None)
                cached = None
        if cached is not None:
            return self._copy_session_shell(cached[1])
        try:
            with open(p, encoding="utf-8") as f:
                # The file may have been atomically replaced after path stat.
                # Charge the actual opened snapshot, not the preceding path size.
                opened = os.fstat(f.fileno())
                fkey = self._json_cache_key(opened)
                data = json.load(f)
                finished = os.fstat(f.fileno())
                stable_source = fkey == self._json_cache_key(finished)
            messages = [_message_from_dict(m) for m in data.get("messages", [])]
            parsed = Session(
                session_id=data.get("session_id", session_id),
                messages=messages,
                created_at=data.get("created_at", _now()),
                title=data.get("title", ""),  # version 1 缺省补默认（向后兼容）
                updated_at=data.get("updated_at", _now()),
                status=data.get("status", _ACTIVE),
                parent_id=data.get("parent_id"),  # version 3: 分支字段缺省向后兼容
                branch_id=data.get("branch_id", ""),
                branch_summary=data.get("branch_summary", ""),
                # M48: model_override 缺省向后兼容（旧 JSON 无键 → None）
                model_override=data.get("model_override"),
                # model-admin design §5.3: 旧 JSON 无 source 键但有覆盖 → 按 "user" 追认
                # （历史写入方均为真人/工具显式选择），否则 None。
                model_override_source=(
                    data.get("model_override_source")
                    or ("user" if data.get("model_override") else None)
                ),
                # M56: pinned/channel 缺省向后兼容（旧 JSON 无键 → 默认值）
                pinned=bool(data.get("pinned", False)),
                channel=data.get("channel", "web"),
                # P1-10: history_anchors 缺省向后兼容（旧 JSON 无键 → {}）
                history_anchors=data.get("history_anchors") or {},
                # P4: legacy JSON 无 scope → 非零旧 anchor 在首次当前-contract build 重算。
                history_anchor_scopes=data.get("history_anchor_scopes") or {},
                # EVO-20260817-b6554376: projection_guard 缺省向后兼容（旧 JSON 无键 → {}）
                projection_guard=data.get("projection_guard") or {},
                # 2026-08-21 (追加式压缩, version 5): 摘要链缺省向后兼容（旧 JSON 无键 → 空）
                fixed_summary=data.get("fixed_summary", ""),
                summary_chain=list(data.get("summary_chain") or []),
                working_state_checkpoint=(
                    dict(data["working_state_checkpoint"])
                    if isinstance(data.get("working_state_checkpoint"), dict)
                    else None
                ),
            )
        except (json.JSONDecodeError, KeyError, ValueError):
            return self._degrade_corrupt_session(p, session_id)
        except Exception:
            return self._degrade_corrupt_session(p, session_id)
        with self._session_json_cache_lock:
            # An oversized transcript is still returned in full; it must not
            # evict the entire hot working set merely to be retained itself.
            if stable_source and fkey[1] <= self._SESSION_JSON_CACHE_SOURCE_BYTES_LIMIT:
                self._session_json_cache[session_id] = (fkey, parsed)
                self._session_json_cache.move_to_end(session_id)
                while (
                    len(self._session_json_cache) > self._SESSION_JSON_CACHE_LIMIT
                    or sum(entry[0][1] for entry in self._session_json_cache.values())
                    > self._SESSION_JSON_CACHE_SOURCE_BYTES_LIMIT
                ):
                    self._session_json_cache.popitem(last=False)
        # 缓存持有私有母本；所有调用方（含首次解析路径）一律拿壳副本——
        # 否则首个调用方的结构变更会污染缓存对象（save 失败后脏对象仍被命中，
        # test_spawn_failure_to_persist_delegated_task 实证）。
        return self._copy_session_shell(parsed)

    def _degrade_corrupt_session(self, p, session_id: str) -> Session:
        """如实降级：文件损坏时备份原始文件（不覆盖丢数据），返回新会话（不伪造恢复）."""
        with self._session_json_cache_lock:
            self._session_json_cache.pop(session_id, None)
        try:
            backup = os.path.splitext(p)[0] + ".corrupt.json"
            with open(p, encoding="utf-8") as src, open(
                backup, "w", encoding="utf-8"
            ) as dst:
                dst.write(src.read())
        except OSError:
            pass  # 备份失败尽力而为
        return Session(session_id=session_id)

    def append(self, session_id: str, message: Message, *, ingress: object | None = None) -> None:
        """追加消息；run 外 append 与 whole-run 互斥，避免长 run 覆盖追加内容。

        agent_trace_leak 2.3/3.6: user-role 消息先经恒等式校验与通道守卫
        （白名单外拒绝/降级 + 审计事件；guard 异常 fail-open；仅作用新写入，
        spec 4.5-1）。非 user-role 消息零影响；测试直调可传 issue_test_ingress()
        显式凭据（spec 5.3.3-4a 测试专用隔离标记）。
        """
        with self.management_lease(session_id), self._session_lock(session_id):
            session = self.load(session_id)
            if message.role == "user":
                message = self._leak_guard_and_invariant(session, message, ingress)
            session.messages.append(message)
            session.updated_at = _now()
            if not session.title and message.role == "user" and not message_is_program_origin(message):
                session.title = _make_title(message.content)
            self._save_locked(session)

    def _leak_guard_and_invariant(
        self, session: Session, message: Message, ingress: object | None
    ) -> Message:
        """user 写入守卫 + 落盘恒等式校验（fail-open；异常放行 + 告警）."""
        session_id = session.session_id
        try:
            from llm_loop.core.trace_leak.user_ingress_guard import (
                GuardAction,
                guard_user_write,
            )

            verdict = guard_user_write(
                session,
                message,
                ingress,
                entry="SessionStore.append",
                data_dir=self._leak_data_dir,
            )
            if verdict.action is GuardAction.DENY:
                # enforce 拒绝：不追加（事件与隔离记录已由 guard 留痕）
                raise _LeakWriteDeniedError(
                    f"user 写入被通道白名单拒绝（会话 {session_id}；"
                    "leak.channel_denied 事件已留痕）"
                )
            message = verdict.message
        except _LeakWriteDeniedError:
            raise
        except Exception:  # noqa: BLE001 — fail-open（spec 4.2-1）
            logging.getLogger(__name__).warning(
                "append 通道守卫异常（fail-open 放行）", exc_info=True
            )
        return self._leak_invariant_check(session_id, message)

    def _leak_invariant_check(self, session_id: str, message: Message) -> Message:
        """落盘恒等式校验（agent_trace_leak 2.3；异常 fail-open 放行 + 告警）."""
        try:
            from llm_loop.core.trace_leak import leak_events
            from llm_loop.core.trace_leak.invariant import (
                correct_mislabeled_metadata,
                metadata_satisfies_invariant,
            )

            if metadata_satisfies_invariant(message.metadata) is False:
                leak_events.emit_leak_event(
                    leak_events.LEAK_MISLABEL_DETECTED,
                    entry="SessionStore.append",
                    session_id=session_id,
                    content=message.content,
                    basis="恒等式违反: program_origin != (origin_layer != user_instruction)",

                )
                message.metadata = correct_mislabeled_metadata(message.metadata)
        except Exception:  # noqa: BLE001 — fail-open（spec 4.2-1）
            logging.getLogger(__name__).warning(
                "append 恒等式校验异常（fail-open 放行）", exc_info=True
            )
        return message

    # ── EVO-20260814: 会话瘦身（保留近期 + 早期摘要到压缩档案，可逆）──
    def trim_session(
        self,
        session_id: str,
        *,
        keep_recent: int = 200,
        archived_dir: str | Path | None = None,
    ) -> dict | None:
        """会话瘦身；与 whole-run lease 互斥，防运行中旧快照覆盖/备份漂移。"""
        if not self.exists(session_id):
            return None
        with self.management_lease(session_id):
            return self._trim_session_unleased(
                session_id, keep_recent=keep_recent, archived_dir=archived_dir
            )

    def _trim_session_unleased(
        self,
        session_id: str,
        *,
        keep_recent: int = 200,
        archived_dir: str | Path | None = None,
    ) -> dict | None:
        """会话瘦身：保留近期 N 条完整消息 + 早期消息摘要到压缩档案.

        设计原则（节 token 不损信息）:
        - keep_recent 范围内的消息完整保留（user/assistant/system/tool 全部）
        - 早期 user/assistant 消息：摘要保留（头 200 字符）
        - 早期 tool 消息：截断为 1 行摘要（"工具名: 状态" + 头 100 字符）
        - 原 session 备份到 archived_dir/<session_id>_<ts>.json（可逆）

        Returns: {"before", "after", "trimmed", "archived_to", "summary_path"}
        会话不存在 → None；已足够短 → 0 瘦身 noop.
        """
        if not self.exists(session_id):
            return None
        # P0-4: load→modify→save 整段持锁（单锁包全身，瘦身期间并发 append 不丢失）
        with self._session_lock(session_id):
            session = self.load(session_id)
            original_count = len(session.messages)
            if original_count <= keep_recent:
                return {"before": original_count, "after": original_count, "trimmed": 0,
                        "archived_to": None, "note": "已足够短，无需瘦身"}

            # 摘要时转 dict（保留原 Message 列表以便 save 序列化）
            msg_dicts = [asdict(m) for m in session.messages]
            keep = list(session.messages[-keep_recent:])  # 完整保留近期（Message 对象）
            early_messages = list(session.messages[:-keep_recent])
            early = list(msg_dicts[:-keep_recent])        # 早期用 dict 摘要

            # INJECTION-GOVERNANCE R5: legacy trim 的 summary JSONL 也是长期摘要面。
            # raw backup 仍保留完整消息；仅派生 summary 将所有 identity episodes 聚合
            # 为一条计数占位，避免模型身份/自我介绍压过主体任务。
            from llm_loop.core.identity_summary import (
                identity_episode_map,
                render_identity_summary_placeholder,
            )

            _identity_map = identity_episode_map(early_messages)
            _identity_starts = sorted(set(_identity_map.values()))
            _identity_first = _identity_starts[0] if _identity_starts else None

            def _summarize(m: dict) -> str:
                role = m.get("role", "")
                content = (m.get("content") or "").strip()
                ts = (m.get("metadata") or {}).get("ts", "")[:19]
                if role == "tool":
                    tname = m.get("tool_name") or "?"
                    return f"[{ts}] tool:{tname} | {content[:100]}"
                if role == "assistant":
                    return f"[{ts}] assistant: {content[:200]}"
                if role == "user":
                    return f"[{ts}] user: {content[:200]}"
                return f"[{role}] {content[:200]}"

            archive_root = Path(archived_dir) if archived_dir else (self._dir / "_trimmed")
            archive_root.mkdir(parents=True, exist_ok=True)
            ts_slug = system_local_now().strftime("%Y%m%d-%H%M%S")
            backup_path = archive_root / f"{session_id}_{ts_slug}.json"
            backup_path.write_text(
                json.dumps(asdict(session), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            summary_path = archive_root / f"{session_id}_{ts_slug}_summary.jsonl"
            with summary_path.open("w", encoding="utf-8") as f:
                for _idx, _message in enumerate(early):
                    if _idx in _identity_map:
                        if _idx == _identity_first:
                            _summary = render_identity_summary_placeholder(len(_identity_starts))
                        else:
                            continue
                    else:
                        _summary = _summarize(_message)
                    f.write(
                        json.dumps({"ts": _now(), "content": _summary}, ensure_ascii=False)
                        + "\n"
                    )

            session.messages = list(keep)
            session.updated_at = _now()
            self._save_locked(session)

            return {
                "before": original_count,
                "after": len(keep),
                "trimmed": len(early),
                "archived_to": str(backup_path),
                "summary_path": str(summary_path),
            }

    def exists(self, session_id: str) -> bool:
        try:
            return os.path.exists(self._path(session_id))
        except ValueError:
            return False

    # ── P1 多会话方法（FR-P1-SES 系列）──
    def _to_meta(self, session: Session) -> SessionMeta:
        return SessionMeta(
            session_id=session.session_id,
            title=_normalized_display_title(
                session.title or "未命名", session.messages, session.session_id
            ),
            created_at=session.created_at,
            updated_at=session.updated_at,
            message_count=len(session.messages),
            status=session.status,
            last_message_preview=_display_preview(session.messages),
            # M56: pinned/channel 透传
            pinned=session.pinned,
            channel=session.channel,
            origin_channel=first_human_ingress_channel(session.messages),
            model_override=session.model_override,
        )

    def list_sessions(self, include_archived: bool = False, *, display_only: bool = False) -> list[SessionMeta]:
        """列出全部会话元数据（M56: 置顶优先，再按 updated_at 降序；归档默认隐藏）."""
        return self.list_sessions_in(self._dir, include_archived=include_archived, display_only=display_only)

    def list_sessions_in(self, sessions_dir: str | Path, include_archived: bool = False, *, display_only: bool = False) -> list[SessionMeta]:
        """按指定目录列出会话元数据（工作区管理：按工作区分区展示，不改变当前根）."""
        target = Path(sessions_dir)
        if display_only:
            # Directory identity is captured once; workspace switches cannot change this read.
            key = (str(target.absolute()), include_archived)
            return list(_display_session_reads.read(key, lambda: self._list_sessions_in(
                target, include_archived=include_archived, display_only=True,
            )))
        return self._list_sessions_in(target, include_archived=include_archived, display_only=False)

    def _list_sessions_in(self, target: Path, include_archived: bool = False, *, display_only: bool = False) -> list[SessionMeta]:
        """list_sessions 实现体（目录参数化；M56 排序语义不变）.

        2026-09-07 CPU 修复：按 (mtime_ns, size) 缓存单文件解析结果——
        跨端同步每 1.5s 轮询一次 list_sessions，此前每轮全量 json.loads
        全部会话文件（275 个/108MB），持续占用 ~20% CPU。文件未变化时
        复用缓存元数据；mtime/size 变化即失效重解析（语义与全量解析一致，
        save 落盘必然更新 mtime）。本轮回收未出现文件对应条目，防删文件泄漏。
        """
        metas: list[SessionMeta] = []
        target_fs = os.path.abspath(os.fspath(target))
        cache_limit = max(1, int(_SESSION_META_CACHE_MAX))
        new_cache: OrderedDict[str, tuple[tuple[int, int, int, int, int], SessionMeta, bool]] = OrderedDict()
        seen_paths: set[str] = set()
        try:
            with os.scandir(target_fs) as scan:
                entries = sorted(
                    (entry for entry in scan if entry.name.endswith(".json") and entry.is_file()),
                    key=lambda entry: entry.name,
                )
        except OSError:
            entries = []
        for entry in entries:
            if entry.name == self._SHARED_SESSION_FILE:
                continue  # 工作区分区后共享会话文件在会话目录内，排除（非会话文件）
            p = entry.path
            seen_paths.add(p)
            try:
                st = entry.stat()
                fkey = session_page_index.source_key(st)
            except OSError:
                continue
            with _SESSION_META_CACHE_LOCK:
                cached = _SESSION_META_CACHE.get(p)
            if cached is not None and cached[0] == fkey and (display_only or cached[2]):
                meta = cached[1]
                new_cache[p] = cached
            elif display_only and (indexed_meta := _display_meta_from_index(p, fkey)) is not None:
                meta = indexed_meta
                new_cache[p] = (fkey, meta, False)
            else:
                try:
                    with open(p, encoding="utf-8") as f:
                        fkey = session_page_index.source_key(os.fstat(f.fileno()))
                        data = json.load(f)
                        stable = fkey == session_page_index.source_key(os.fstat(f.fileno()))
                except (json.JSONDecodeError, OSError):
                    continue
                meta = _session_meta_from_disk_json(data, os.path.splitext(entry.name)[0])
                if not stable:
                    continue
                if display_only:
                    # Heal missing/older-schema display sidecars once, without
                    # changing canonical session JSON.
                    session_page_index.publish_display_meta(p, meta.to_dict(), fkey)
                new_cache[p] = (fkey, meta, True)
            new_cache.move_to_end(p)
            while len(new_cache) > cache_limit:
                new_cache.popitem(last=False)
            if meta.status == _ARCHIVED and not include_archived:
                continue
            metas.append(meta)
        with _SESSION_META_CACHE_LOCK:
            for cached_path in list(_SESSION_META_CACHE):
                if os.path.dirname(cached_path) == target_fs and cached_path not in seen_paths:
                    _SESSION_META_CACHE.pop(cached_path, None)
            for cached_path, cached_value in new_cache.items():
                _SESSION_META_CACHE[cached_path] = cached_value
                _SESSION_META_CACHE.move_to_end(cached_path)
            while len(_SESSION_META_CACHE) > cache_limit:
                _SESSION_META_CACHE.popitem(last=False)
        # M56: 置顶会话优先（同置顶级别内保持 updated_at 降序；稳定排序保证相对序不变）
        metas.sort(key=lambda m: m.updated_at, reverse=True)
        metas.sort(key=lambda m: not m.pinned)
        return metas

    def get_meta(self, session_id: str) -> SessionMeta | None:
        """单会话元数据；不存在返回 None（如实标注，不伪造）."""
        if not self.exists(session_id):
            return None
        return self._to_meta(self.load(session_id))

    def history_revision(self, session_id: str) -> str | None:
        """Cheap source-change hint; never a substitute for a history read or proof.

        Both the transcript and independent event/retraction source participate.
        No message body is parsed. Unavailable evidence means no revision hint.
        """
        session_id = _validate_session_id(session_id)
        self._pin_session_location(session_id)
        self._check_identity_read(session_id)
        try:
            path = self._path(session_id)
            st = os.stat(path)
            source = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            event_stamp = None
            store = self._event_store
            if store is not None and getattr(store, "enabled", False):
                reader = getattr(store, "history_source_stamp", None)
                if not callable(reader):
                    return None
                event_stamp = reader(session_id)
                if event_stamp is None:
                    return None
            elif self._read_path_source != "session_json":
                return None
            return hashlib.sha256(
                repr((path, self._read_path_source, source, event_stamp)).encode("utf-8")
            ).hexdigest()
        except (OSError, ValueError):
            return None

    def parent_id_of(self, session_id: str) -> str:
        """轻量只读：会话的 parent_id（缓存优先；与 load().parent_id 等价）.

        M3 验收后续（agents/tree 源站 5-13s）：subagent runner 的
        durable 拓扑交叉验证原先走全量 load()（707 候选 ×
        全量 JSON 解析 + pin/identity/replay 重路径）。本方法：
        - 缓存优先：复用 _SESSION_META_CACHE（(mtime_ns,size) 键，文件
          变更即失效）；miss 时按需读一次该文件入缓存（同时
          为 list_sessions 预热；条目构造共用
          _session_meta_from_disk_json，与列表路径一致）。
        - 与 load().parent_id 等价：session_json 读路径（默认）下 load()
          返回的 parent_id 即本文件顶层 parent_id；会话文件不存在/
          不可解析时 load() fail-open 返回新会话（parent_id=None）→
          此处同样返回 ""（调用方 fail-closed 交叉验证语义
          不变）。不做 load() 的归属 pin/身份校验/retraction
          overlay/event replay 等重路径，也不产生任何写副作用。
        """
        try:
            path = self._path(session_id)
        except ValueError:
            return ""
        try:
            st = os.stat(path)
            fkey = session_page_index.source_key(st)
        except OSError:
            return ""
        with _SESSION_META_CACHE_LOCK:
            cached = _SESSION_META_CACHE.get(path)
        if cached is not None and cached[0] == fkey and cached[2]:
            return str(cached[1].parent_id or "")
        try:
            with open(path, encoding="utf-8") as f:
                fkey = session_page_index.source_key(os.fstat(f.fileno()))
                data = json.load(f)
                stable = fkey == session_page_index.source_key(os.fstat(f.fileno()))
        except (json.JSONDecodeError, OSError):
            return ""
        meta = _session_meta_from_disk_json(data, str(session_id))
        if not stable:
            return ""
        with _SESSION_META_CACHE_LOCK:
            _SESSION_META_CACHE[path] = (fkey, meta, True)
            _SESSION_META_CACHE.move_to_end(path)
            while len(_SESSION_META_CACHE) > _SESSION_META_CACHE_MAX:
                _SESSION_META_CACHE.popitem(last=False)
        return str(meta.parent_id or "")

    # ── M56（Web/飞书会话同步）：置顶 + 来源通道 ──
    def set_pinned(self, session_id: str, pinned: bool) -> bool:
        """置顶/取消置顶；运行中会话拒绝管理写。"""
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                old_pinned = session.pinned
                session.pinned = bool(pinned)
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {
                    "field": "pinned",
                    "changes": {"pinned": {"from": old_pinned, "to": bool(pinned)}},
                },
            )
        return True

    def set_model_override(
        self, session_id: str, model_ref: str | None, *, source: str | None = "user"
    ) -> bool:
        """model-admin design §7.6: 设置/清除会话级模型覆盖（管理写路径）。

        model_ref=None → 清除覆盖（source 一并置空）；非空 → canonical
        "provider/model"（校验由调用方完成，本方法只持久化）。
        与 set_pinned 同语义：management_lease + session lock 下读改写；
        运行中会话由 management_lease 拒绝覆盖（in-run authority 不被踩）。
        """
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                old_ref = session.model_override
                old_source = session.model_override_source
                session.model_override = str(model_ref).strip() if model_ref else None
                session.model_override_source = (
                    (source or "user") if session.model_override else None
                )
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {
                    "field": "model_override",
                    "changes": {
                        "model_override": {"from": old_ref, "to": session.model_override},
                        "model_override_source": {
                            "from": old_source,
                            "to": session.model_override_source,
                        },
                    },
                },
            )
        return True

    def set_channel(self, session_id: str, channel: str) -> bool:
        """标记会话来源通道；运行中会话拒绝覆盖元数据。"""
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                if session.channel != "web" and session.channel:
                    return True
                old_channel = session.channel
                session.channel = channel or "web"
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {
                    "field": "channel",
                    "changes": {"channel": {"from": old_channel, "to": session.channel}},
                },
            )
        return True

    def search(self, query: str, top_k: int = 10) -> list[dict]:
        """按元数据标题 + 内容关键词检索会话（FR-P1-SES-06）.

        Returns:
            [{"meta": SessionMeta, "summary": 命中摘要, "location": 命中位置}]
        """
        from llm_loop.memory.retrieve import extract_keywords

        keywords = extract_keywords(query)
        hits: list[dict] = []
        for p in sorted(self._dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            session = Session(
                session_id=data.get("session_id", p.stem),
                messages=[_message_from_dict(m) for m in data.get("messages", [])],
                created_at=data.get("created_at", _now()),
                title=data.get("title", ""),
                updated_at=data.get("updated_at", _now()),
                status=data.get("status", _ACTIVE),
                # M56: pinned/channel 缺省向后兼容
                pinned=bool(data.get("pinned", False)),
                channel=data.get("channel", "web"),
            )
            meta = self._to_meta(session)
            # 标题命中
            title_hit = query.lower() in (meta.title or "").lower()
            # 内容命中
            content_hit_loc = -1
            content_summary = ""
            for i, m in enumerate(session.messages):
                hay = f"{m.content} {m.tool_name or ''}".lower()
                if any(k in hay for k in keywords):
                    content_hit_loc = i
                    content_summary = m.content[:120]
                    break
            if title_hit or content_hit_loc >= 0:
                hits.append(
                    {
                        "meta": meta,
                        "summary": content_summary
                        if content_hit_loc >= 0
                        else (meta.title or "未命名"),
                        "location": "标题" if title_hit else f"消息#{content_hit_loc}",
                    }
                )
            if len(hits) >= top_k:
                break
        return hits

    def archive(self, session_id: str) -> bool:
        """归档会话；运行中会话拒绝管理写。"""
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                old_status = session.status
                session.status = _ARCHIVED
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {
                    "field": "status",
                    "changes": {"status": {"from": old_status, "to": _ARCHIVED}},
                },
            )
        return True

    def unarchive(self, session_id: str) -> bool:
        """取消归档；运行中会话拒绝管理写。"""
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            if not self.exists(session_id):
                return False
            with self._session_lock(session_id):
                session = self.load(session_id)
                old_status = session.status
                session.status = _ACTIVE
                self._save_locked(session)
            self._event_append(
                session_id,
                "session.meta_changed",
                {
                    "field": "status",
                    "changes": {"status": {"from": old_status, "to": _ACTIVE}},
                },
            )
        return True

    def delete(self, session_id: str) -> bool:
        """物理删除主会话 + sidecar；未终态外部资源存在时先 fail-closed。"""
        if not self.exists(session_id):
            return False
        with self.management_lease(session_id):
            p = self._path(session_id)
            if not os.path.exists(p):
                return False
            blocker_fn = self._delete_resource_blocker_fn
            if blocker_fn is not None:
                try:
                    blocker = blocker_fn(session_id)
                except SessionExternalResourceBusyError:
                    raise
                except Exception as exc:  # noqa: BLE001 - 无法证明资源已终态时拒绝破坏SoT
                    raise SessionExternalResourceBusyError(
                        "外部资源状态无法确认；为保留执行归属事实，拒绝物理删除。"
                    ) from exc
                if blocker:
                    raise SessionExternalResourceBusyError(str(blocker))
            try:
                with self._session_lock(session_id):
                    # 先durable标记不可恢复；崩溃/部分清理后也绝不允许旧sid重新活跃。
                    self._mark_identity_deleted(session_id)
                    if self._delete_sidecars_fn is not None:
                        self._delete_sidecars_fn(session_id)
                    event_delete = getattr(self._event_store, "delete_session", None)
                    if callable(event_delete):
                        event_delete(session_id)
                    # Display metadata contains title/preview. Do not report a
                    # successful physical deletion if that private copy remains.
                    with suppress(FileNotFoundError):
                        os.unlink(session_page_index.display_meta_path(p))
                    os.unlink(p)
                    with suppress(OSError):
                        os.unlink(session_page_index.index_path(p))
                # owner tombstone与稳定lock/run.lock故意保留：旧sid不可跨workspace重新分配。
                self._unpin_session_location(session_id)
                return True
            except Exception:  # noqa: BLE001 — destructive cleanup失败必须如实返回false
                logger.exception("物理删除会话失败（可能已部分清理sidecar）: sid=%s", session_id)
                return False

    # ── EVO-20260810-3188682f: 会话分支 ──
    def create_branch(self, seed: BranchSeed) -> Session:
        """分支会话重建入口（R9-P3-03：Session 构造知识收归 SessionStore 侧）.

        自 fork.py:149-160 纯 move——构造字段序（seed 快照已求值）、fail-open
        try-except + logger.warning 语义原样；fork 侧只负责 BranchSeed 组装
        （design T4-C 切分线：数据生成 ↔ 持久化分界）。
        """
        branch = Session(
            session_id=seed.new_session_id,
            messages=seed.messages_prefix,
            created_at=seed.created_at,
            title=seed.title,
            parent_id=seed.parent_id,
            branch_id=seed.branch_id,
            branch_summary=seed.branch_summary,
            channel=seed.channel,
        )
        try:
            # EVO-20260920: 分支会话同样锚定当前根。
            self._pin_session_location(seed.new_session_id)
            self.save(branch)
        except Exception as exc:  # noqa: BLE001 — fail-open
            logger.warning("fork session JSON 保存失败（fail-open）: %s", exc)
        return branch

    def fork(
        self,
        session_id: str,
        branch_point_index: int | None = None,
        branch_summary: str = "",
    ) -> str:
        """从稳定父快照分叉；父会话运行中时 fail-fast，避免分到旧持久化状态。"""
        from llm_loop.event_log.fork import fork_session

        if not self.exists(session_id):
            raise ValueError(f"源会话不存在: {session_id}")
        with self.management_lease(session_id):
            report = fork_session(
                self._event_store,
                self,
                session_id,
                fork_point=branch_point_index,
                branch_summary=branch_summary,
            )
        if not report.success:
            raise ValueError(report.error)
        return report.new_session_id

    @staticmethod
    def _default_branch_summary(parent: Session, branch_point_index: int) -> str:
        """分支摘要（确定性，不调 LLM）：分叉点后最近一条 assistant 消息前 200 字符."""
        for m in reversed(parent.messages[branch_point_index:]):
            if m.role == "assistant" and m.content:
                return m.content[:200]
        return ""

    def branches(self, session_id: str) -> list[SessionMeta]:
        """列出以 session_id 为父的全部分支会话元数据（不含父自身；按 updated_at 降序）.

        父会话自身可用 get_meta 查询；分支会话经 get_meta/fork 后可继续探索。
        """
        metas: list[SessionMeta] = []
        for p in sorted(self._dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if data.get("parent_id") != session_id:
                continue
            messages = data.get("messages", [])
            branch_sid = data.get("session_id", p.stem)
            metas.append(
                SessionMeta(
                    session_id=branch_sid,
                    title=_normalized_display_title(data.get("title") or "未命名", messages, branch_sid),
                    created_at=data.get("created_at", ""),
                    updated_at=data.get("updated_at", data.get("created_at", "")),
                    message_count=len(messages),
                    status=data.get("status", _ACTIVE),
                    last_message_preview=_display_preview(messages),
                    pinned=bool(data.get("pinned", False)),
                    channel=data.get("channel", "web"),
                    origin_channel=first_human_ingress_channel(messages),
                    model_override=data.get("model_override"),
                )
            )
        metas.sort(key=lambda m: m.updated_at, reverse=True)
        return metas
