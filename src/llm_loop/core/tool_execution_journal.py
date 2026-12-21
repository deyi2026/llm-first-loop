"""Reusable crash-safe tool execution journal.

This module owns only mechanical execution facts. It never decides whether a tool
should be called, retried, or considered semantically sufficient. A caller that has
a durable assistant(tool_calls) declaration may use the journal to record
``declared -> started -> finished -> receipt_committed``. Recovery closes incomplete
states without automatically re-executing a tool whose outcome is unknown.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from llm_loop.core.message import Message, MessageSource, ToolResultStatus
from llm_loop.core.run_context import current_run_generation, current_workspace_root
from llm_loop.core.session import Session, SessionStore, _validate_session_id
from llm_loop.event_log.model import build_message_payload

logger = logging.getLogger(__name__)

# 进展指纹不把失败回执当作有效进展；状态值来自 ToolResultStatus。
_FAILURE_RESULT_STATUSES = frozenset({"failure", "error", "timeout", "blocked", "unauthorized"})
# 倒计时/累计时长类易变片段：同一等待状态不因时间数字变化被误判为新进展。
_VOLATILE_DURATION_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:ms|s|sec|secs|second|seconds|分钟|秒|分)"
    r"|(?:elapsed|remaining|duration|waited|cumulative|累计|实际时长|剩余|已等待)[^,;，；\n]{0,24}",
    re.IGNORECASE,
)


def result_status_value(message: Message | None) -> str:
    """工具回执状态字符串；不可读返回空串（不伪造）."""
    if message is None:
        return ""
    try:
        status = getattr(message, "status", None)
        return str(getattr(status, "value", status) or "")
    except Exception:  # noqa: BLE001
        return ""


def result_content_fingerprint(message: Message | None) -> str:
    """工具结果的稳定内容指纹（不含 execution_id/代次/轮次等本次运行元数据）.

    优先使用工具回执自身声明的 ``metadata.result_fingerprint``；否则对
    status + 规范化 content 计算 SHA-256。不可读返回空串（调用方按未知处理）。
    """
    if message is None:
        return ""
    try:
        metadata = getattr(message, "metadata", None) or {}
        explicit = str(metadata.get("result_fingerprint") or "")
        if explicit:
            return explicit
        status_text = result_status_value(message)
        content = str(getattr(message, "content", "") or "")
        normalized = " ".join(_VOLATILE_DURATION_RE.sub(" ", content).split())
        return hashlib.sha256(
            f"{status_text}\x00{normalized}".encode("utf-8", "replace")
        ).hexdigest()
    except Exception:  # noqa: BLE001 — 不可读即空
        return ""


class _EffectBinding:
    """Process-local bridge from one WAL execution attempt to a mechanical tool effect."""

    __slots__ = (
        "journal",
        "session_id",
        "execution_id",
        "round_no",
        "tool_call_id",
        "tool_name",
        "workspace_root",
        "origin_run_generation",
        "lease_fence",
        "_authority_lock",
        "_revoked",
    )

    def __init__(
        self,
        *,
        journal: ToolExecutionJournal,
        session_id: str,
        execution_id: str,
        round_no: int,
        tool_call_id: str,
        tool_name: str,
        workspace_root: str,
        origin_run_generation: str,
        lease_fence: Callable[[], bool] | None = None,
    ) -> None:
        self.journal = journal
        self.session_id = session_id
        self.execution_id = execution_id
        self.round_no = round_no
        self.tool_call_id = tool_call_id
        self.tool_name = tool_name
        self.workspace_root = workspace_root
        self.origin_run_generation = str(origin_run_generation or "")
        # R1 effect fence: probe "is the run still the writable authority?" at
        # each physical mutation commit (fleet lease capability). None keeps the
        # pre-R1 behavior (generation fencing only).
        self.lease_fence = lease_fence
        self._authority_lock = threading.RLock()
        self._revoked = False

    @property
    def revoked(self) -> bool:
        with self._authority_lock:
            return bool(self._revoked)

    def revoke(self) -> None:
        # The same lock is held for the physical commit authority window.  A timeout
        # therefore cannot return while a previously-authorized commit is still running;
        # otherwise it revokes before a late worker can enter that window.
        with self._authority_lock:
            self._revoked = True


_current_effect_binding: contextvars.ContextVar[_EffectBinding | None] = contextvars.ContextVar(
    "llm_loop_tool_effect_binding", default=None
)
_current_effect_bindings: contextvars.ContextVar[dict[str, _EffectBinding] | None] = (
    contextvars.ContextVar("llm_loop_tool_effect_bindings", default=None)
)


def current_tool_effect_binding() -> _EffectBinding | None:
    """Return the exact process-local execution binding visible to the current tool call."""
    return _current_effect_binding.get()


@contextlib.contextmanager
def activate_effect_binding_for_call(tool_call_id: str) -> Iterator[None]:
    """Select one binding from a batch before copying context into the tool worker thread."""
    bindings = _current_effect_bindings.get()
    binding = bindings.get(str(tool_call_id or "")) if bindings else None
    if binding is None:
        yield
        return
    token = _current_effect_binding.set(binding)
    try:
        yield
    finally:
        _current_effect_binding.reset(token)


def revoke_effect_binding_for_call(tool_call_id: str) -> bool:
    """Revoke one process-local effect capability after timeout/cancellation."""
    call_id = str(tool_call_id or "")
    bindings = _current_effect_bindings.get()
    binding = bindings.get(call_id) if bindings else None
    if binding is None:
        current = _current_effect_binding.get()
        if current is not None and current.tool_call_id == call_id:
            binding = current
    if binding is None:
        return False
    binding.revoke()
    return True


# EVO-20261014-459a8a1e: effect 拒绝分层诊断码（与提案 taxonomy 对齐）。
FENCE_CODE_LEASE = "E3_LEASE_FENCE"
FENCE_CODE_GENERATION = "E4_GENERATION_AUTHORITY"


@dataclass(frozen=True)
class EffectAuthorityVerdict:
    """One deterministic, bool-compatible verdict of a mutation-authority probe.

    ``bool(verdict)`` 保留既有调用方语义；被拒时 ``code`` 指认真实层
    （E3 lease fence / E4 generation authority），``facts`` 携带该层机器事实。
    """

    allowed: bool
    code: str = ""
    reason: str = ""
    facts: dict[str, object] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.allowed


def format_effect_denial(verdict: EffectAuthorityVerdict, *, action: str) -> str:
    """Deterministic unauthorized-receipt body naming the true fence layer.

    EVO-20261014-459a8a1e: 统一 effect 拒绝文案，拒绝回执必须指认真实层，不再笼统
    写 "run lease fenced"（该文案曾把 E4 代际失权误导为 E3 lease 问题）。
    """
    code = verdict.code or "E0_EFFECT_AUTHORITY"
    facts = " ".join(f"{k}={v}" for k, v in sorted((verdict.facts or {}).items()))
    parts = [f"[状态: unauthorized] [{code}] effect authority 丢失"]
    if verdict.reason:
        parts.append(f"真实层: {verdict.reason}")
    if facts:
        parts.append(f"facts: {facts}")
    parts.append(f"fail-closed 拒绝动作: {action}")
    return " | ".join(parts)


@contextlib.contextmanager
def current_effect_mutation_authority() -> Iterator[EffectAuthorityVerdict]:
    """Expose the current tool attempt's exact mutation capability, if any.

    Direct/control-plane callers without a ToolExecutionJournal binding retain legacy
    behavior. Runtime model-tool calls receive a binding and therefore exact attempt/run
    fencing without each actuator reimplementing ownership logic.

    EVO-20261014-459a8a1e: yields a bool-compatible verdict that names the true
    denial layer (E3 lease fence / E4 generation authority) plus machine facts, so
    rejection receipts stop pointing diagnostics at the wrong layer.
    """
    binding = _current_effect_binding.get()
    if binding is None:
        yield EffectAuthorityVerdict(allowed=True)
        return
    with binding.journal.effect_mutation_authority(binding) as verdict:
        yield verdict


class ToolExecutionJournal:
    """One mechanical WAL contract shared by LoopEngine and SubAgentRunner."""

    def __init__(
        self,
        *,
        event_store: Any | None,
        result_root: str | Path,
        session_store: SessionStore,
        event_append: Callable[[str, str, dict], Any] | None = None,
        message_event_append: Callable[[Session, Message], Any] | None = None,
        receipt_committed_hook: Callable[[str, Message], object] | None = None,
    ) -> None:
        self.event_store = event_store
        self.result_root = Path(result_root)
        self.session_store = session_store
        self._event_append_override = event_append
        self._message_event_append_override = message_event_append
        self._receipt_committed_hook = receipt_committed_hook
        # EVO-20260915-789eb9d5：receipt 提交单调计数（非收敛守卫持久写入探针）
        self._receipt_commit_count = 0
        # R1 effect fence：session 粘性围栏——某 session 的 lease 权威一旦被观测
        # 丢失，本进程内该 session 之后的 binding 全部以 revoked 起步（child 停止
        # 产生新副作用）。进程本地态，不落盘；真正的权威判定在 store（lease）。
        self._fence_guard = threading.Lock()
        self._effect_fenced_sessions: set[str] = set()

    @property
    def enabled(self) -> bool:
        return self.event_store is not None and bool(getattr(self.event_store, "enabled", False))

    @property
    def receipt_commit_count(self) -> int:
        """已落盘 receipt 提交数（单调递增；EVO-20260915-789eb9d5 守卫探针）."""
        return self._receipt_commit_count

    def _append_event(self, session_id: str, event_type: str, payload: dict) -> Any | None:
        if self._event_append_override is not None:
            return self._event_append_override(session_id, event_type, payload)
        store = self.event_store
        if store is None or not bool(getattr(store, "enabled", False)):
            return None
        try:
            return store.append(session_id, event_type, payload)
        except Exception:  # noqa: BLE001 - observability transport is fail-open
            logger.warning("tool execution WAL event write failed: %s", event_type, exc_info=True)
            return None

    def _append_message_event(self, sess: Session, msg: Message) -> Any | None:
        if self._message_event_append_override is not None:
            return self._message_event_append_override(sess, msg)
        store = self.event_store
        if store is None or not bool(getattr(store, "enabled", False)):
            return None
        try:
            return store.append(
                sess.session_id,
                "message.appended",
                build_message_payload(
                    index=len(sess.messages) - 1,
                    role=msg.role,
                    content=msg.content,
                    source=msg.source.value,
                    tool_call_id=msg.tool_call_id,
                    status=msg.status.value if msg.status else None,
                    tool_name=msg.tool_name,
                    error_detail=msg.error_detail,
                    tool_calls=msg.tool_calls,
                    reasoning_content=msg.reasoning_content,
                    metadata=msg.metadata,
                ),
            )
        except Exception:  # noqa: BLE001 - recovery never re-executes on logging failure
            logger.warning("tool execution recovery message event write failed", exc_info=True)
            return None

    @staticmethod
    def execution_id(session_id: str, round_no: int, call: Any) -> str:
        """Stable attempt id without exposing raw arguments in the event stream."""
        raw = json.dumps(
            {
                "session_id": str(session_id),
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(getattr(call, "id", "") or ""),
                "tool_name": str(getattr(call, "name", "") or ""),
                "arguments": getattr(call, "arguments", {}) or {},
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]

    def result_path(self, session_id: str, execution_id: str) -> Path:
        sid = _validate_session_id(session_id)
        safe_id = hashlib.sha256(str(execution_id).encode("utf-8", "replace")).hexdigest()[:32]
        return self.result_root / sid / f"{safe_id}.json"

    @staticmethod
    def message_snapshot(message: Message) -> dict[str, Any]:
        return {
            "role": message.role,
            "content": message.content,
            "source": message.source.value,
            "tool_call_id": message.tool_call_id,
            "status": message.status.value if message.status else None,
            "tool_name": message.tool_name,
            "error_detail": message.error_detail,
            "tool_calls": message.tool_calls,
            "reasoning_content": message.reasoning_content,
            "duration_ms": message.duration_ms,
            "metadata": dict(message.metadata or {}),
        }

    @staticmethod
    def message_from_snapshot(snapshot: dict[str, Any]) -> Message:
        status = None
        raw_status = snapshot.get("status")
        if raw_status:
            with contextlib.suppress(ValueError):
                status = ToolResultStatus(str(raw_status))
        source = MessageSource.SYSTEM
        with contextlib.suppress(ValueError):
            source = MessageSource(str(snapshot.get("source") or "system"))
        raw_role = str(snapshot.get("role") or "tool")
        role = cast(
            Literal["user", "assistant", "tool", "system"],
            raw_role if raw_role in {"user", "assistant", "tool", "system"} else "tool",
        )
        return Message(
            role=role,
            content=str(snapshot.get("content") or ""),
            source=source,
            tool_call_id=str(snapshot.get("tool_call_id") or "") or None,
            status=status,
            tool_name=str(snapshot.get("tool_name") or "") or None,
            error_detail=snapshot.get("error_detail"),
            tool_calls=snapshot.get("tool_calls"),
            reasoning_content=snapshot.get("reasoning_content"),
            duration_ms=float(snapshot.get("duration_ms") or 0.0),
            metadata=dict(snapshot.get("metadata") or {}),
        )

    def declared(self, sess: Session, call: Any, *, round_no: int) -> str:
        """Persist declaration after the assistant(tool_calls) frame is durable."""
        execution_id = self.execution_id(sess.session_id, round_no, call)
        args_raw = json.dumps(
            getattr(call, "arguments", {}) or {},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        event = self._append_event(
            sess.session_id,
            "tool.execution.declared",
            {
                "execution_id": execution_id,
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(getattr(call, "id", "") or ""),
                "tool_name": str(getattr(call, "name", "") or ""),
                "args_sha256": hashlib.sha256(args_raw.encode("utf-8", "replace")).hexdigest(),
            },
        )
        if self.enabled and event is None:
            return ""
        return execution_id

    def started(self, session_id: str, *, execution_id: str, round_no: int, call: Any) -> bool:
        """Persist started before execution; enabled WAL must confirm durability."""
        if not self.enabled:
            return True
        event = self._append_event(
            session_id,
            "tool.execution.started",
            {
                "execution_id": execution_id,
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(getattr(call, "id", "") or ""),
                "tool_name": str(getattr(call, "name", "") or ""),
            },
        )
        return event is not None

    @contextlib.contextmanager
    def effect_context(
        self,
        *,
        session_id: str,
        execution_id: str,
        round_no: int,
        call: Any,
        workspace_root: str,
        lease_fence: Callable[[], bool] | None = None,
    ) -> Iterator[None]:
        """Bind one exact WAL attempt to effect-aware tool code without changing its schema."""
        sid = _validate_session_id(session_id)
        binding = _EffectBinding(
            journal=self,
            session_id=sid,
            execution_id=str(execution_id),
            round_no=int(round_no or 0),
            tool_call_id=str(getattr(call, "id", "") or ""),
            tool_name=str(getattr(call, "name", "") or ""),
            workspace_root=str(Path(workspace_root).expanduser().resolve()),
            origin_run_generation=str(current_run_generation.get() or ""),
            lease_fence=lease_fence,
        )
        if self.effect_fence_lost(sid):
            # R1 sticky fence: once lease authority loss was observed for this
            # session in this process, later bindings start revoked.
            binding.revoke()
        token = _current_effect_binding.set(binding)
        try:
            yield
        finally:
            _current_effect_binding.reset(token)

    @contextlib.contextmanager
    def effect_bindings(
        self,
        *,
        session_id: str,
        execution_ids: dict[str, str],
        round_no: int,
        calls: list[Any],
        workspace_root: str,
        lease_fence: Callable[[], bool] | None = None,
    ) -> Iterator[None]:
        """Bind a batch by provider tool_call_id; ToolRegistry selects the active call mechanically."""
        sid = _validate_session_id(session_id)
        workspace = str(Path(workspace_root).expanduser().resolve())
        fence_lost = self.effect_fence_lost(sid)
        bindings: dict[str, _EffectBinding] = {}
        for call in calls:
            call_id = str(getattr(call, "id", "") or "")
            execution_id = str(execution_ids.get(call_id) or "")
            if not call_id or not execution_id:
                continue
            binding = _EffectBinding(
                journal=self,
                session_id=sid,
                execution_id=execution_id,
                round_no=int(round_no or 0),
                tool_call_id=call_id,
                tool_name=str(getattr(call, "name", "") or ""),
                workspace_root=workspace,
                origin_run_generation=str(current_run_generation.get() or ""),
                lease_fence=lease_fence,
            )
            if fence_lost:
                # R1 sticky fence (batch path): see effect_context.
                binding.revoke()
            bindings[call_id] = binding
        token = _current_effect_bindings.set(bindings)
        try:
            yield
        finally:
            _current_effect_bindings.reset(token)

    @contextlib.contextmanager
    def effect_mutation_authority(self, binding: _EffectBinding) -> Iterator[EffectAuthorityVerdict]:
        """Hold exact attempt + run ownership across one physical mutation commit.

        R1: when the binding carries a lease fence capability (fleet run), the
        physical commit window first probes "is this run still the writable
        authority?".  A lost fence revokes the binding and marks the session
        sticky-fenced, so later commits fail closed without re-probing disk.

        EVO-20261014-459a8a1e: yields :class:`EffectAuthorityVerdict` so callers can
        report the true denial layer (E3 vs E4) with machine facts instead of a
        misleading generic "run lease fenced" line.
        """
        with binding._authority_lock:
            if binding._revoked:
                yield EffectAuthorityVerdict(
                    allowed=False,
                    code=FENCE_CODE_LEASE,
                    reason="binding 已撤销（此前已观测到 lease 权威丢失，本进程粘性围栏）",
                    facts={"session_id": binding.session_id, "sticky_fence": True},
                )
                return
            fence = binding.lease_fence
            if fence is not None:
                allowed = False
                probe_error = ""
                try:
                    allowed = bool(fence())
                except Exception as exc:  # noqa: BLE001 - unreadable truth fails closed
                    allowed = False
                    probe_error = f"{type(exc).__name__}: {exc}"
                if not allowed:
                    binding.revoke()
                    self.mark_effect_fence_lost(binding.session_id)
                    yield EffectAuthorityVerdict(
                        allowed=False,
                        code=FENCE_CODE_LEASE,
                        reason=(
                            "fleet lease 探针判定本 run 已非可写权威（lease 过期/被接管）"
                            + ("；探针读取异常按 fail-closed 处理" if probe_error else "")
                        ),
                        facts={
                            "session_id": binding.session_id,
                            "sticky_fence": False,
                            "probe": probe_error or "false",
                        },
                    )
                    return
            generation = str(binding.origin_run_generation or "")
            # Empty generation is legacy/non-run use. Preserve old behavior rather than
            # inventing ownership; runtime-owned effects always carry a generation now.
            if not generation:
                yield EffectAuthorityVerdict(allowed=True)
                return
            # Facts 采集须在 run_generation_authority 窗口外：该 CM 持
            # _run_save_tokens_guard 横跨 yield，窗口内再取 active_run_generation
            # 会同线程死锁（best-effort，读值与权威判定的微小竞态可接受）。
            try:
                current_generation = str(
                    self.session_store.active_run_generation(binding.session_id)
                )
            except Exception:  # noqa: BLE001 - facts are best-effort observability
                current_generation = ""
            with self.session_store.run_generation_authority(
                binding.session_id, generation
            ) as owned:
                if not owned or binding._revoked:
                    yield EffectAuthorityVerdict(
                        allowed=False,
                        code=FENCE_CODE_GENERATION,
                        reason=(
                            "本 attempt 绑定的 run 代际已不是当前权威代际"
                            "（新 run 已接管或旧 run 已收口）"
                            if not binding._revoked
                            else "提交窗口内 binding 被撤销（attempt 失去权威）"
                        ),
                        facts={
                            "session_id": binding.session_id,
                            "binding_generation": generation,
                            "current_generation": str(current_generation or "(inactive)"),
                        },
                    )
                    return
                yield EffectAuthorityVerdict(allowed=True)

    def mark_effect_fence_lost(self, session_id: str) -> None:
        """R1: sticky, process-local. Lease authority for this session was observed lost."""
        sid = _validate_session_id(session_id)
        with self._fence_guard:
            self._effect_fenced_sessions.add(sid)

    def effect_fence_lost(self, session_id: str) -> bool:
        """R1: has lease authority loss been observed for this session in this process?"""
        sid = _validate_session_id(session_id)
        with self._fence_guard:
            return sid in self._effect_fenced_sessions

    @staticmethod
    def _canonical_effect_scope(workspace_root: str, canonical_path: str) -> tuple[str, str] | None:
        workspace = Path(workspace_root).expanduser().resolve()
        target = Path(canonical_path).expanduser().resolve()
        try:
            target.relative_to(workspace)
        except ValueError:
            return None
        return str(workspace), str(target)

    @staticmethod
    def _sha256_bytes(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _sha256_file(path: Path) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size

    def effect_prepared(
        self,
        session_id: str,
        *,
        execution_id: str,
        round_no: int,
        tool_call_id: str,
        tool_name: str,
        workspace_root: str,
        canonical_path: str,
        effect_kind: str,
        before_bytes: bytes,
        expected_after_bytes: bytes,
    ) -> bool:
        """Durably record exact file bytes intended for mutation before the mutation can occur."""
        if not self.enabled:
            return True
        scope = self._canonical_effect_scope(workspace_root, canonical_path)
        if scope is None:
            return False
        workspace, target = scope
        event = self._append_event(
            _validate_session_id(session_id),
            "tool.execution.effect_prepared",
            {
                "execution_id": str(execution_id),
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(tool_call_id or ""),
                "tool_name": str(tool_name or ""),
                "effect_kind": str(effect_kind or ""),
                "workspace_root": workspace,
                "canonical_path": target,
                "before_sha256": self._sha256_bytes(before_bytes),
                "before_size": len(before_bytes),
                "expected_after_sha256": self._sha256_bytes(expected_after_bytes),
                "expected_after_size": len(expected_after_bytes),
            },
        )
        return event is not None

    def effect_observed(
        self,
        *,
        session_id: str,
        execution_id: str,
        round_no: int,
        tool_call_id: str,
        tool_name: str,
        workspace_root: str,
        canonical_path: str,
        effect_kind: str,
        actual_after_bytes: bytes,
        expected_after_bytes: bytes,
        actual_mtime_ns: int | None = None,
        artifact_ref: str = "",
    ) -> bool:
        """Record the exact post-write bytes observed by the tool; failure never invents durability."""
        if not self.enabled:
            return False
        scope = self._canonical_effect_scope(workspace_root, canonical_path)
        if scope is None:
            return False
        workspace, target = scope
        actual_sha = self._sha256_bytes(actual_after_bytes)
        expected_sha = self._sha256_bytes(expected_after_bytes)
        event = self._append_event(
            _validate_session_id(session_id),
            "tool.execution.effect_observed",
            {
                "execution_id": str(execution_id),
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(tool_call_id or ""),
                "tool_name": str(tool_name or ""),
                "effect_kind": str(effect_kind or ""),
                "workspace_root": workspace,
                "canonical_path": target,
                "actual_after_sha256": actual_sha,
                "actual_size": len(actual_after_bytes),
                "actual_mtime_ns": actual_mtime_ns,
                "matches_expected": actual_sha == expected_sha,
                "artifact_ref": str(artifact_ref or ""),
            },
        )
        return event is not None

    def effect_snapshot(
        self, session_id: str, execution_id: str, *, workspace_root: str
    ) -> dict[str, Any] | None:
        """Read current file identity for one durable effect without inferring execution causation."""
        store = self.event_store
        if store is None or not bool(getattr(store, "enabled", False)) or not store.exists(session_id):
            return None
        prepared: dict[str, Any] | None = None
        observed: dict[str, Any] | None = None
        finished = False
        for event in store.read(_validate_session_id(session_id)) or []:
            payload = getattr(event, "payload", None) or {}
            if str(payload.get("execution_id") or "") != str(execution_id):
                continue
            etype = str(getattr(event, "type", ""))
            if etype == "tool.execution.finished":
                finished = True
            elif etype == "tool.execution.effect_prepared":
                prepared = dict(payload)
            elif etype == "tool.execution.effect_observed":
                observed = dict(payload)
        if prepared is None:
            return None

        base: dict[str, Any] = {
            "execution_id": str(execution_id),
            "effect_kind": str(prepared.get("effect_kind") or ""),
            "workspace_root": str(prepared.get("workspace_root") or ""),
            "canonical_path": str(prepared.get("canonical_path") or ""),
            "before_sha256": str(prepared.get("before_sha256") or ""),
            "expected_after_sha256": str(prepared.get("expected_after_sha256") or ""),
            "effect_observed_durable": observed is not None,
            # A durable prepared fact means mutation may have been attempted even if a
            # separately expected started row is unavailable/corrupt. Never infer
            # non-execution from that partial log shape.
            "execution_outcome": "finished" if finished else "unknown",
            "causation_proven": False,
            "auto_reexecuted": False,
            "path_inspected": False,
        }
        requested_workspace = str(Path(workspace_root).expanduser().resolve())
        if requested_workspace != base["workspace_root"]:
            base["effect_state"] = "workspace_mismatch"
            return base
        scope = self._canonical_effect_scope(base["workspace_root"], base["canonical_path"])
        if scope is None:
            base["effect_state"] = "path_outside_workspace"
            return base
        _workspace, target_text = scope
        target = Path(target_text)
        try:
            current_sha, current_size = self._sha256_file(target)
        except FileNotFoundError:
            base["effect_state"] = "missing"
            base["path_inspected"] = True
            return base
        except OSError as exc:
            base["effect_state"] = "unreadable"
            base["read_error_type"] = type(exc).__name__
            return base
        base["path_inspected"] = True
        base["current_sha256"] = current_sha
        base["current_size"] = current_size
        if current_sha == base["expected_after_sha256"]:
            base["effect_state"] = "current_matches_expected_after"
        elif current_sha == base["before_sha256"]:
            base["effect_state"] = "current_matches_before"
        else:
            base["effect_state"] = "current_diverged"
        if observed is not None:
            base["observed_actual_after_sha256"] = str(observed.get("actual_after_sha256") or "")
            base["observed_matches_expected"] = bool(observed.get("matches_expected"))
        return base

    def finished(
        self,
        session_id: str,
        *,
        execution_id: str,
        round_no: int,
        call: Any,
        tool_message: Message,
    ) -> str:
        """Durably store the exact future tool receipt before ordinary history append."""
        snapshot = {
            "version": 1,
            "session_id": str(session_id),
            "execution_id": str(execution_id),
            "origin_run_generation": str(current_run_generation.get() or ""),
            "round": int(round_no or 0),
            "tool_call_id": str(getattr(call, "id", "") or ""),
            "tool_name": str(getattr(call, "name", "") or ""),
            "message": self.message_snapshot(tool_message),
        }
        raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()
        path = self.result_path(session_id, execution_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(raw, encoding="utf-8")
            with contextlib.suppress(OSError):
                tmp.chmod(0o600)
            tmp.replace(path)
            with contextlib.suppress(OSError):
                path.chmod(0o600)
        finally:
            tmp.unlink(missing_ok=True)
        self._append_event(
            session_id,
            "tool.execution.finished",
            {
                "execution_id": execution_id,
                "origin_run_generation": str(current_run_generation.get() or ""),
                "round": int(round_no or 0),
                "tool_call_id": str(getattr(call, "id", "") or ""),
                "tool_name": str(getattr(call, "name", "") or ""),
                "result_state_sha256": digest,
                "result_state_chars": len(raw),
                "status": tool_message.status.value if tool_message.status else None,
            },
        )
        return digest

    def load_result(
        self, session_id: str, execution_id: str, *, expected_sha256: str
    ) -> Message | None:
        if not expected_sha256:
            return None
        try:
            raw = self.result_path(session_id, execution_id).read_text(encoding="utf-8")
            if hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest() != expected_sha256:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get("execution_id") != execution_id:
                return None
            message = payload.get("message")
            return self.message_from_snapshot(message) if isinstance(message, dict) else None
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def receipt_committed(
        self,
        session_id: str,
        *,
        execution_id: str,
        round_no: int,
        tool_call_id: str,
        tool_name: str,
        result_state_sha256: str = "",
        recovered: bool = False,
        tool_message: Message | None = None,
        origin_run_generation: str = "",
    ) -> bool:
        event = self._append_event(
            session_id,
            "tool.execution.receipt_committed",
            {
                "execution_id": execution_id,
                "origin_run_generation": str(
                    origin_run_generation or current_run_generation.get() or ""
                ),
                "round": int(round_no or 0),
                "tool_call_id": str(tool_call_id or ""),
                "tool_name": str(tool_name or ""),
                "result_state_sha256": str(result_state_sha256 or ""),
                # 稳定内容指纹（不含执行 ID/代次/轮次）与状态：供跨 Run 进展判断复用。
                "result_status": result_status_value(tool_message),
                "result_content_sha256": result_content_fingerprint(tool_message),
                "recovered": bool(recovered),
            },
        )
        # With WAL enabled, keep the exact sidecar until the commit fact itself is
        # durable. A later repair can settle from the already-durable tool receipt.
        committed = bool(self.enabled and event is not None)
        if committed:
            # EVO-20260915-789eb9d5：单调推进"持久写入"探针计数（守卫熔断条件②）
            self._receipt_commit_count += 1
        if not self.enabled or event is not None:
            with contextlib.suppress(OSError, ValueError):
                self.result_path(session_id, execution_id).unlink(missing_ok=True)
        if committed and tool_message is not None and self._receipt_committed_hook is not None:
            try:
                self._receipt_committed_hook(session_id, tool_message)
            except Exception:  # noqa: BLE001 - commit truth survives derived-cache failure
                logger.warning("tool receipt committed hook failed", exc_info=True)
        return committed

    def recover(self, session_id: str, sess: Session) -> int:
        """Close incomplete WAL facts without automatically re-executing a tool."""
        store = self.event_store
        if store is None or not bool(getattr(store, "enabled", False)) or not store.exists(session_id):
            return 0
        try:
            states: dict[str, dict[str, Any]] = {}
            for event in store.read(session_id) or []:
                etype = str(getattr(event, "type", ""))
                if not etype.startswith("tool.execution."):
                    continue
                payload = getattr(event, "payload", None) or {}
                execution_id = str(payload.get("execution_id") or "")
                if not execution_id:
                    continue
                state = states.setdefault(execution_id, {"declared_seq": int(event.seq)})
                if etype == "tool.execution.declared":
                    state.update({"declared": payload, "declared_seq": int(event.seq)})
                elif etype == "tool.execution.started":
                    state["started"] = payload
                elif etype == "tool.execution.finished":
                    state["finished"] = payload
                elif etype == "tool.execution.receipt_committed":
                    state["committed"] = payload

            recovered = 0
            for execution_id, state in sorted(
                states.items(), key=lambda item: int(item[1].get("declared_seq") or 0)
            ):
                declared = state.get("declared")
                if not isinstance(declared, dict) or state.get("committed"):
                    continue
                call_id = str(declared.get("tool_call_id") or "")
                tool_name = str(declared.get("tool_name") or "")
                round_no = int(declared.get("round") or 0)
                origin_run_generation = str(declared.get("origin_run_generation") or "")
                if not call_id:
                    continue
                finished = state.get("finished")
                existing_receipt = next(
                    (m for m in sess.messages if m.role == "tool" and m.tool_call_id == call_id),
                    None,
                )
                if existing_receipt is not None:
                    self.receipt_committed(
                        session_id,
                        execution_id=execution_id,
                        round_no=round_no,
                        tool_call_id=call_id,
                        tool_name=tool_name,
                        result_state_sha256=str(
                            (finished or {}).get("result_state_sha256")
                            if isinstance(finished, dict)
                            else ""
                        ),
                        recovered=True,
                        tool_message=existing_receipt,
                        origin_run_generation=origin_run_generation,
                    )
                    continue

                declaration_present = any(
                    m.role == "assistant"
                    and any(
                        str((tc or {}).get("id") or "") == call_id
                        for tc in (m.tool_calls or [])
                    )
                    for m in sess.messages
                )
                if not declaration_present:
                    continue

                if isinstance(finished, dict):
                    result_sha = str(finished.get("result_state_sha256") or "")
                    msg = self.load_result(
                        session_id, execution_id, expected_sha256=result_sha
                    )
                    if msg is None:
                        msg = Message(
                            role="tool",
                            content=(
                                "[状态: error] execution_completed=true; "
                                "result_unavailable_after_restart=true; auto_reexecuted=false"
                            ),
                            source=MessageSource.SYSTEM,
                            tool_call_id=call_id,
                            tool_name=tool_name,
                            status=ToolResultStatus.ERROR,
                            metadata={
                                "tool_execution_recovery": {
                                    "state": "finished_result_unavailable",
                                    "auto_reexecuted": False,
                                    "execution_id": execution_id,
                                }
                            },
                        )
                elif state.get("started"):
                    result_sha = ""

                    effect = self.effect_snapshot(
                        session_id,
                        execution_id,
                        workspace_root=current_workspace_root.get(),
                    )
                    effect_suffix = (
                        f"; effect_state={effect['effect_state']}; causation_proven=false"
                        if effect is not None and effect.get("effect_state")
                        else ""
                    )
                    recovery_meta: dict[str, Any] = {
                        "state": "started_outcome_unknown",
                        "auto_reexecuted": False,
                        "execution_id": execution_id,
                    }
                    if effect is not None:
                        recovery_meta["effect"] = effect
                    msg = Message(
                        role="tool",
                        content=(
                            "[状态: error] execution_outcome=unknown_after_restart; "
                            f"auto_reexecuted=false{effect_suffix}"
                        ),
                        source=MessageSource.SYSTEM,
                        tool_call_id=call_id,
                        tool_name=tool_name,
                        status=ToolResultStatus.ERROR,
                        metadata={"tool_execution_recovery": recovery_meta},
                    )
                else:
                    result_sha = ""
                    msg = Message(
                        role="tool",
                        content=(
                            "[状态: error] executed=false; reason_code=restart_before_execution; "
                            "auto_reexecuted=false"
                        ),
                        source=MessageSource.SYSTEM,
                        tool_call_id=call_id,
                        tool_name=tool_name,
                        status=ToolResultStatus.ERROR,
                        metadata={
                            "tool_execution_recovery": {
                                "state": "declared_not_started",
                                "auto_reexecuted": False,
                                "execution_id": execution_id,
                            }
                        },
                    )
                sess.messages.append(msg)
                message_event = self._append_message_event(sess, msg)
                if message_event is not None:
                    self.receipt_committed(
                        session_id,
                        execution_id=execution_id,
                        round_no=round_no,
                        tool_call_id=call_id,
                        tool_name=tool_name,
                        result_state_sha256=result_sha,
                        recovered=True,
                        tool_message=msg,
                        origin_run_generation=origin_run_generation,
                    )
                recovered += 1
            if recovered:
                self.session_store.save(sess)
            return recovered
        except Exception:  # noqa: BLE001 - recovery is fail-open and never auto-reexecutes
            logger.warning("tool execution WAL recovery failed; no tool was re-executed", exc_info=True)
            return 0
