"""LoopEngine 生命周期/持久化包装 mixin.

把同步 run 包装、一次性会话入口、资源关闭、Workspace 会话分区、恢复通道与
最终回答记忆沉淀从 engine.py 核心五阶段循环中拆出；纯职责迁移，行为保持不变。
"""

# pyright: reportAttributeAccessIssue=false, reportGeneralTypeIssues=false

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from llm_loop.core.run_context import (
    DispatchBinding,
    WaitBudget,
    bind_dispatch_context,
    current_model_fallback_allowed,
    current_wait_budget,
    current_wait_cancel_check,
)
from llm_loop.core.run_context import (
    current_model_label as _current_model_label,
)
from llm_loop.core.run_context import (
    current_reasoning_effort as _current_reasoning_effort,
)
from llm_loop.core.run_context import (
    current_reasoning_mode as _current_reasoning_mode,
)
from llm_loop.core.run_context import (
    current_run_generation as _current_run_generation,
)
from llm_loop.core.run_context import (
    current_session_id as _current_session_id,
)
from llm_loop.core.run_context import (
    current_task_execution as _current_task_execution,
)
from llm_loop.core.run_context import (
    current_workspace_root as _current_workspace_root,
)
from llm_loop.core.trace_leak.ingress_token import (
    IngressToken,
)
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_session_id as _current_ingress_session_id,
)
from llm_loop.core.trace_leak.ingress_token import (
    current_ingress_token as _current_ingress_token,
)

if TYPE_CHECKING:
    from llm_loop.core.loop.engine import LoopEngine, LoopResult
    from llm_loop.llm.client import StreamDelta

logger = logging.getLogger(__name__)

def _resolve_run_task(session_id: str, run_workspace: str, data_dir: Any) -> Any:
    """Only a Host-owned binding after the real Run lease can activate a Task."""
    from llm_loop.tools.task_runtime import resolve_task_execution_for_run

    return resolve_task_execution_for_run(
        session_id=session_id, workspace_root=run_workspace, data_dir=data_dir
    )


def _resolve_run_workspace(session_id: str, run_workspace: str, data_dir: Any) -> str:
    """A Host-signed Task Lease binds this Run to the lane worktree it signed."""
    from llm_loop.tools.task_runtime import resolve_signed_run_workspace

    return resolve_signed_run_workspace(
        session_id=session_id, workspace_root=run_workspace, data_dir=data_dir
    )


def _dispatch_operator_event_budget(
    *,
    engine_event_store: Any,
    admin_plan: Any,
    t1_plan: Any,
    event_plan: Any,
    event: Any,
    session_id: str,
    workspace_root: str,
    run_generation: str,
    user_text: str,
    ingress: object,
) -> Any:
    """Pick the ONE active operator plan (mutual exclusion is enforced by
    the caller) and prepare its per-event budget execution: admin-once CAS
    plan, T1 budgeted-write plan, or the signed web event plan. The plan's
    event store must be the engine's own EventStore instance — a foreign
    store binding fails closed. Imports stay function-local exactly like
    the original inline branches (no new module-level cross-plane imports)."""
    from llm_loop.resources.task_budget_admin_once import (
        prepare_admin_once_event_budget,
    )
    from llm_loop.resources.task_budget_event_authority import (
        prepare_signed_web_event_budget,
    )
    from llm_loop.resources.task_budget_store import TaskBudgetDeniedError
    from llm_loop.resources.task_budget_t1_web_profile import (
        prepare_t1_web_event_budget,
    )

    chosen = (
        admin_plan if admin_plan is not None
        else t1_plan if t1_plan is not None
        else event_plan
    )
    if chosen is None:
        raise TaskBudgetDeniedError("operator_budget_event_scope_invalid")
    if engine_event_store is not chosen.event_store:
        raise TaskBudgetDeniedError("operator_budget_event_store_mismatch")
    if admin_plan is not None:
        return prepare_admin_once_event_budget(
            plan=admin_plan, event=event, session_id=session_id,
            workspace_root=workspace_root, run_generation=run_generation,
            user_text=user_text, ingress=ingress,
        )
    if t1_plan is not None:
        return prepare_t1_web_event_budget(
            plan=t1_plan, event=event, session_id=session_id,
            workspace_root=workspace_root, run_generation=run_generation,
            user_text=user_text, ingress=ingress,
        )
    return prepare_signed_web_event_budget(
        plan=event_plan, event=event, session_id=session_id,
        workspace_root=workspace_root, run_generation=run_generation,
        user_text=user_text, ingress=ingress,
    )


class _RunEntrypointMixin:
    def _retire_runtime_session_state(self, session_id: str) -> None:
        """Drop evicted process-local session hints while preserving every durable SoT."""
        sid = str(session_id or "")
        if not sid:
            return
        for attr in (
            "_cache_last_model_by_session",
            "_err1210_attempted",
            "_last_request_msg_count_by_session",
        ):
            mapping = getattr(self, attr, None)
            if isinstance(mapping, dict):
                mapping.pop(sid, None)
        monitor = getattr(self, "_cache_monitor", None)
        if monitor is not None:
            try:
                monitor.reset_session(sid)
            except Exception:  # noqa: BLE001 - retirement is best-effort process hygiene
                logger.debug("runtime state retirement cache monitor fail-open", exc_info=True)
        guard = getattr(self, "_cache_guard", None)
        if guard is not None:
            try:
                guard.reset_session(sid)
            except Exception:  # noqa: BLE001 - retirement is best-effort process hygiene
                logger.debug("runtime state retirement cache guard fail-open", exc_info=True)
        validator = getattr(self, "validator", None)
        if validator is not None and callable(getattr(validator, "reset_session", None)):
            try:
                validator.reset_session(sid)
            except Exception:  # noqa: BLE001 - advisory validator state is reconstructible
                logger.debug("runtime state retirement validator fail-open", exc_info=True)

    # ── 主入口 ──
    def run_stream(
        self, session_id: str, user_text: str, model: str | None = None,
        reasoning_effort: str | None = None,
        reasoning_mode: str | None = None,
        *, ingress: object | None = None, user_metadata: dict[str, Any] | None = None,
    ) -> Iterator[StreamDelta]:
        """单条用户消息的完整循环（流式）：逐 content delta yield，结束返回 LoopResult.

        ASGI/同步生成器允许同一 generator 在不同 ``contextvars.Context`` 中被
        继续驱动。run 的 sid/workspace/reasoning/model 上下文因此不能只在生成器入口
        set 一次；每次推进 inner generator 前都重新播种，返回 delta 前立刻恢复调用方
        Context。这样 runner-disabled 直驱 SSE 与后台 worker 语义一致，且不污染调用方。
        """
        # run admission与workspace transition同锁：先登记active并捕获workspace，
        # 再释放门；后续workspace切换看到active集合后fail-fast。
        with self._workspace_transition_guard:
            runner = getattr(self, "runner", None)
            if (
                runner is not None
                and runner.enabled
                and not runner.is_worker()
                and runner.is_running(session_id)
            ):
                from llm_loop.core.loop.runner import SessionBusyError

                raise SessionBusyError(
                    f"会话 {session_id} 已有进行中的 run（跨入口互斥，请稍后重试）"
                )
            with self._sync_guard:
                if session_id in self._sync_active:
                    from llm_loop.core.loop.runner import SessionBusyError

                    raise SessionBusyError(
                        f"会话 {session_id} 已有进行中的同步 run（互斥，请稍后重试）"
                    )
            # 同步取消标记生命周期与 run 对齐（1.5）：必须在本轮 active 发布前
            # 清理上一轮残留。若先 add(active) 再 discard，会存在真实 lost-stop 窗口：
            # /stop 已观察到 active 并返回“已受理”，随后却被这里清掉。
            # workspace transition guard 保证标准 admission 不并发；第二次 sync 检查
            # 保留为防御性互斥，确保清理期间任何尚未发布的 stop 只会得到 noop，
            # 一旦 active 发布，之后 accepted 的 stop 绝不会再被初始化路径删除。
            self._sync_cancel_discard(session_id)
            with self._sync_guard:
                if session_id in self._sync_active:
                    from llm_loop.core.loop.runner import SessionBusyError

                    raise SessionBusyError(
                        f"会话 {session_id} 已有进行中的同步 run（互斥，请稍后重试）"
                    )
                self._sync_active.add(session_id)
            run_workspace = self.workspace_root or ""

        _human_ingress = ingress if isinstance(ingress, IngressToken) else None

        run_effort = reasoning_effort or ""
        run_reasoning_mode = (reasoning_mode or "auto").strip().lower()
        if run_reasoning_mode not in {"auto", "off", "on"}:
            run_reasoning_mode = "auto"
        run_model_label = ""
        run_model_fallback_allowed = False
        # BackgroundRunner seeds the exact public RunHandle generation.  Direct/sync runs
        # have no external handle, so mint an equally strong internal generation once and
        # replay it into every generator-resume Context for the whole admitted run.
        run_generation = str(_current_run_generation.get() or uuid.uuid4().hex)
        run_wait_budget = WaitBudget()

        def _wait_cancelled() -> bool:
            if runner is None:
                return False
            snap = runner.get_handle(session_id)
            if snap is not None:
                return bool(
                    snap.get("run_generation") == run_generation and snap.get("cancelled")
                )
            # Validate after reading the session-scoped cancel flag: an old
            # child may retain this checker while its parent retires and a new
            # synchronous run starts. Do not nest SessionStore/Runner locks.
            return bool(
                runner.is_cancelled(session_id)
                and self.session.active_run_generation(session_id) == run_generation
            )
        _run_stack = ExitStack()
        _run_save_token: object | None = None
        _budget_execution: Any = None
        _task_execution: Any = None
        _event_step_scope: ExitStack | None = None
        inner = None
        dispatch_binding: list[DispatchBinding] = []
        @contextmanager
        def _bound_run_context():
            nonlocal _event_step_scope
            sid_token = _current_session_id.set(session_id)
            task_token = _current_task_execution.set(_task_execution)
            generation_token = _current_run_generation.set(run_generation)
            wait_budget_token = current_wait_budget.set(run_wait_budget)
            wait_cancel_token = current_wait_cancel_check.set(_wait_cancelled)
            ws_token = _current_workspace_root.set(run_workspace)
            effort_token = _current_reasoning_effort.set(run_effort)
            reasoning_mode_token = _current_reasoning_mode.set(run_reasoning_mode)
            model_token = _current_model_label.set(run_model_label)
            fallback_token = current_model_fallback_allowed.set(run_model_fallback_allowed)
            bound_ingress = ingress if isinstance(ingress, IngressToken) else None
            ingress_token = _current_ingress_token.set(bound_ingress)
            ingress_sid_token = _current_ingress_session_id.set(
                session_id if bound_ingress is not None else ""
            )
            try:
                # For I5-E, the *real* user EventStore event is appended inside
                # the first next(inner), not before it. Its post-append callback
                # can enter the same step scope to bind the newly admitted
                # zero budget before any Provider/Tool dispatch. Subsequent
                # generator resumptions bind that budget on entry as usual.
                with ExitStack() as step_scope, bind_dispatch_context(dispatch_binding):
                    _event_step_scope = step_scope
                    try:
                        if _budget_execution is not None:
                            from llm_loop.resources.task_budget_dispatch import bind_task_budget

                            step_scope.enter_context(
                                bind_task_budget(_budget_execution, cleanup_scope=True)
                            )
                        yield
                    finally:
                        _event_step_scope = None
            finally:
                _current_ingress_session_id.reset(ingress_sid_token)
                _current_ingress_token.reset(ingress_token)
                current_model_fallback_allowed.reset(fallback_token)
                _current_model_label.reset(model_token)
                _current_reasoning_mode.reset(reasoning_mode_token)
                _current_reasoning_effort.reset(effort_token)
                _current_workspace_root.reset(ws_token)
                current_wait_cancel_check.reset(wait_cancel_token)
                current_wait_budget.reset(wait_budget_token)
                _current_run_generation.reset(generation_token)
                _current_task_execution.reset(task_token)
                _current_session_id.reset(sid_token)
        try:
            self._run_state_mgr.activate(session_id)
            from llm_loop.runtime.cli_admission import cli_state_admission, engine_cli_binding

            # State lock -> whole-run lock. The state lock is released before
            # model execution; the run lock remains owned by _run_stack.
            with cli_state_admission(engine_cli_binding(self)):
                if not _run_stack.enter_context(self.session.run_lease(session_id)):
                    from llm_loop.core.loop.runner import SessionBusyError
                    raise SessionBusyError(f"会话 {session_id} 正由另一进程执行，请稍后重试")
            _run_save_token = self.session._activate_run_save_token(
                session_id, run_generation=run_generation
            )
            # EVO-20260919-f119847d: 同会话真人 run 启动即重铸丢失的 wake grant。
            # 仅未委派 human ingress（委派 token 不能再委派——wake 递归禁令不变）；
            # 装配未注入钩子或 re-arm 自身失败均 fail-open，绝不阻断真人 run。
            if _human_ingress is not None and not _human_ingress.delegated:
                _rearm = getattr(self, "rearm_wake_grants", None)
                if callable(_rearm):
                    try:
                        _rearm(session_id, _human_ingress)
                    except Exception:  # noqa: BLE001 - rearm must never block a human run
                        logger.warning("wake grant re-arm 失败（fail-open）", exc_info=True)
            # A bound session's Run workspace comes from the signed Lane, never
            # from the ambient engine root; unbound sessions are unchanged. The
            # activation gate below still re-verifies every authority fact.
            run_workspace = _resolve_run_workspace(
                session_id, run_workspace, self.settings.data_dir
            )
            _task_execution = _resolve_run_task(session_id, run_workspace, self.settings.data_dir)
            # I5-A: a separately operator-signed, zero-send Web intent may be
            # consumed only after the real Run lease, generation and human
            # ingress exist. Ordinary production routes install no intent.
            from llm_loop.resources.task_budget_admin_once import (
                active_admin_once_plan,
            )
            from llm_loop.resources.task_budget_authority import (
                active_signed_web_budget_intent,
                prepare_signed_web_run_budget,
            )
            from llm_loop.resources.task_budget_dispatch import (
                bind_task_budget,
                register_active_task_budget,
                unregister_active_task_budget,
            )
            from llm_loop.resources.task_budget_event_authority import (
                active_signed_web_event_plan,
            )
            from llm_loop.resources.task_budget_run_scope import prepare_offline_run_budget
            from llm_loop.resources.task_budget_store import TaskBudgetDeniedError
            from llm_loop.resources.task_budget_t1_web_profile import active_t1_web_plan

            _event_plan = active_signed_web_event_plan()
            _admin_plan = active_admin_once_plan()
            _t1_plan = active_t1_web_plan()
            if sum((
                _event_plan is not None, _admin_plan is not None,
                _t1_plan is not None,
                active_signed_web_budget_intent() is not None,
            )) > 1:
                raise TaskBudgetDeniedError("operator_budget_mutually_exclusive_authority")
            # A startup-restricted Web session can NEVER fall back to an
            # unbounded/default Run through queue-recovery, direct Engine,
            # interjection, or another alternate Web endpoint.
            _restricted_sid = getattr(self, "_task_budget_restricted_session_id", None)
            if (
                _restricted_sid == session_id
                and _admin_plan is None and _event_plan is None and _t1_plan is None
            ):
                raise TaskBudgetDeniedError("restricted_web_session_requires_budget_plan")
            # Cross-review P1: a bound T1 plan is a dedicated budget path —
            # the signed-web/offline fixture preparation must NOT run first
            # (the missing ``_t1_plan is None`` term let a T1 session fall
            # back into prepare_signed_web_run_budget / the offline budget).
            if _event_plan is None and _admin_plan is None and _t1_plan is None:
                _budget_execution = prepare_signed_web_run_budget(
                    session_id=session_id,
                    workspace_root=run_workspace,
                    run_generation=run_generation,
                    user_text=user_text, ingress=ingress,
                )
                if _budget_execution is None:
                    # Original I4-A offline fixture, exactly as before.
                    _budget_execution = prepare_offline_run_budget(
                        session_id=session_id, workspace_root=run_workspace,
                        run_generation=run_generation, ingress=ingress,
                    )
            def _register_budget(execution: Any) -> None:
                register_active_task_budget(execution)
                # The registration lives through inner.close() and is
                # identity-removed BEFORE the Session run lease is released.
                _run_stack.callback(unregister_active_task_budget, execution)
                # Runner.cancel can be accepted after _sync_active publish
                # but before this budget registration. Re-read that exact
                # accepted Stop AFTER installing the callback, so no
                # already-cancelled Run obtains a fresh budget window.
                if runner is not None and runner.is_cancelled(session_id):
                    execution.request_stop(
                        reason=runner.cancel_reason(session_id) or "runner_stop"
                    )
            if _budget_execution is not None:
                _register_budget(_budget_execution)
            def _on_human_event(event: Any) -> None:
                nonlocal _budget_execution
                if _event_plan is None and _admin_plan is None and _t1_plan is None:
                    return
                if _budget_execution is not None or _event_step_scope is None:
                    raise TaskBudgetDeniedError("operator_budget_event_scope_invalid")
                _budget_execution = _dispatch_operator_event_budget(
                    engine_event_store=getattr(self, "_event_store", None),
                    admin_plan=_admin_plan, t1_plan=_t1_plan, event_plan=_event_plan,
                    event=event, session_id=session_id, workspace_root=run_workspace,
                    run_generation=run_generation, user_text=user_text, ingress=ingress,
                )
                _register_budget(_budget_execution)
                _event_step_scope.enter_context(
                    bind_task_budget(_budget_execution, cleanup_scope=True)
                )
            with self._run_acquired_callbacks_guard:
                on_run_acquired = self._run_acquired_callbacks.get(session_id)
            inner = self._run_stream_inner(
                session_id, user_text, model,
                run_save_token=_run_save_token, on_run_acquired=on_run_acquired,
                ingress=ingress, user_metadata=user_metadata,
                on_human_event_appended=(
                    _on_human_event
                    if _event_plan is not None or _admin_plan is not None or _t1_plan is not None
                    else None
                ),
            )

            while True:
                with _bound_run_context():
                    try:
                        delta = next(inner)
                    except StopIteration as exc:
                        return exc.value
                    # inner 可在工具轮临时把 effort 调成 low，也会在每轮刷新 model label；
                    # 捕获后跨 yield 保存，下一次即使换 Context 也精确恢复本 run 状态。
                    run_effort = _current_reasoning_effort.get()
                    run_reasoning_mode = _current_reasoning_mode.get() or run_reasoning_mode
                    run_model_label = _current_model_label.get()
                    run_model_fallback_allowed = current_model_fallback_allowed.get()
                try:
                    yield delta
                except GeneratorExit:
                    # 手动驱动替代 yield-from 后，必须显式把 close 注入 inner，
                    # 才能保留部分回答落盘/孤儿 tool_calls 合成取消回执语义。
                    with _bound_run_context():
                        inner.close()
                    raise
        finally:
            if inner is not None:
                # 非 GeneratorExit 异常/消费者 throw 的防御性收尾；已结束/已关闭时幂等。
                try:
                    with _bound_run_context():
                        inner.close()
                except Exception:  # noqa: BLE001 — 清理失败不覆盖原始异常
                    logger.warning("run_stream inner close 失败（fail-open）", exc_info=True)
            # inner 已完成/关闭：当前run的in-memory Session绑定不再需要，立即释放整段历史引用。
            with self._run_state_mgr.guard:
                self._run_sessions.pop(session_id, None)
            for retired_sid in self._run_state_mgr.release(session_id):
                self._retire_runtime_session_state(retired_sid)
            if _run_save_token is not None:
                self.session._deactivate_run_save_token(session_id, _run_save_token)
            if _budget_execution is not None:
                # Seal the root before releasing its Session lease so a
                # stale async callback cannot send more after this Run ends.
                # Any prior user_stop reason is retained by the CAS store;
                # persistence uncertainty cannot undo the local stop latch.
                try:
                    _reason = (
                        runner.cancel_reason(session_id)
                        if runner is not None else ""
                    ) or "run_ended"
                    _budget_execution.seal_at_run_end(reason=_reason)
                except Exception:  # noqa: BLE001 - cleanup must retain terminal truth
                    logger.exception(
                        "task budget Run-end seal unconfirmed: session=%s "
                        "generation=%s; physical_quiescence_verified=false",
                        session_id, run_generation,
                    )
            _run_stack.close()
            with self._sync_guard:
                self._sync_active.discard(session_id)
            # 同步 run 注销 → 同步取消登记一并移除（1.5：标记生命周期与 run 对齐，
            # 支撑第二次 /stop 幂等与恢复轮可再停止）
            self._sync_cancel_discard(session_id)



    def run(
        self: LoopEngine,
        session_id: str,
        user_text: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        reasoning_mode: str | None = None,
        *,
        ingress: object | None = None,
        user_metadata: dict[str, Any] | None = None,
    ) -> LoopResult:
        """单条用户消息的完整循环（run_stream 的同步聚合包装，签名/返回不变）.

        model: 可选，本次对话覆盖使用的 LLM 模型（None 用装配模型，Web 模型切换用）。
        ingress: agent_trace_leak 3.5——人类输入通道凭据（缺省 None 向后兼容）。
        """
        it = self.run_stream(
            session_id, user_text, model, reasoning_effort=reasoning_effort,
            reasoning_mode=reasoning_mode,
            ingress=ingress, user_metadata=user_metadata,
        )
        while True:
            try:
                next(it)
            except StopIteration as exc:
                return exc.value




    def _run_with_acquired(
        self: LoopEngine,
        session_id: str,
        user_text: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        reasoning_mode: str | None = None,
        *,
        on_run_acquired: Any = None,
        expected_workspace_epoch: int | None = None,
        ingress: object | None = None,
        user_metadata: dict[str, Any] | None = None,
    ) -> LoopResult:
        """内部同步入口：首个generator推进前校验session解析时的workspace epoch。"""
        marker = self._session_lifecycle._install_run_acquired_callback(session_id, on_run_acquired)
        it = self.run_stream(
            session_id, user_text, model=model, reasoning_effort=reasoning_effort,
            reasoning_mode=reasoning_mode, ingress=ingress, user_metadata=user_metadata,
        )
        try:
            # 首次next执行run_stream admission；与epoch校验同处workspace guard内，
            # 一旦_sync_active登记完成即可释放guard，后续transition会因active而拒绝。
            with self._workspace_transition_guard:
                self._session_lifecycle._assert_workspace_epoch(expected_workspace_epoch)
                try:
                    next(it)
                except StopIteration as exc:
                    return exc.value
            while True:
                try:
                    next(it)
                except StopIteration as exc:
                    return exc.value
        finally:
            try:
                it.close()
            finally:
                self._session_lifecycle._clear_run_acquired_callback(session_id, marker)

    def _run_stream_with_acquired(
        self: LoopEngine,
        session_id: str,
        user_text: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        reasoning_mode: str | None = None,
        *,
        on_run_acquired: Any = None,
        expected_workspace_epoch: int | None = None,
        ingress: object | None = None,
        user_metadata: dict[str, Any] | None = None,
    ):
        """内部流式入口：首次推进时原子校验workspace epoch并完成run admission。"""
        marker = self._session_lifecycle._install_run_acquired_callback(session_id, on_run_acquired)
        it = self.run_stream(
            session_id, user_text, model=model, reasoning_effort=reasoning_effort,
            reasoning_mode=reasoning_mode, ingress=ingress, user_metadata=user_metadata,
        )
        try:
            with self._workspace_transition_guard:
                self._session_lifecycle._assert_workspace_epoch(expected_workspace_epoch)
                try:
                    first = next(it)
                except StopIteration as exc:
                    return exc.value
            yield first
            return (yield from it)
        finally:
            try:
                it.close()
            finally:
                self._session_lifecycle._clear_run_acquired_callback(session_id, marker)

    # ---- R9-B5-W2-01 委托壳：职责面已迁 SessionLifecycle（engine_services/session_lifecycle.py），
    # 公开直调面（web/routes、feishu/bridge、tests）签名不变 ----

    def _sync_cancel_discard(self: LoopEngine, session_id: str) -> None:
        """移除会话级同步取消标记（委托 SessionLifecycle；feishu/tests 直调面）."""
        self._session_lifecycle._sync_cancel_discard(session_id)

    def workspace_snapshot(self: LoopEngine):
        """（委托 SessionLifecycle）"""
        return self._session_lifecycle.workspace_snapshot()

    def workspace_transition(self: LoopEngine):
        """（委托 SessionLifecycle）"""
        return self._session_lifecycle.workspace_transition()

    def prepare_workspace(
        self: LoopEngine, workspace_root: str, workspace_id: str | None = None
    ) -> Path:
        """（委托 SessionLifecycle）"""
        return self._session_lifecycle.prepare_workspace(workspace_root, workspace_id)

    def set_workspace(
        self,
        workspace_root: str,
        workspace_id: str | None = None,
        *,
        prepared_sessions_dir: Path | None = None,
    ) -> None:
        """（委托 SessionLifecycle）"""
        self._session_lifecycle.set_workspace(
            workspace_root, workspace_id, prepared_sessions_dir=prepared_sessions_dir
        )

    def _remember(self: LoopEngine, final_answer: str, session_id: str, sess) -> None:
        """记忆块解析落盘（委托 SessionLifecycle；feishu/bridge 直调面）."""
        self._session_lifecycle._remember(final_answer, session_id, sess)

    def run_single(self: LoopEngine, user_text: str, model: str | None = None, *, ingress: object | None = None) -> LoopResult:
        """一次性便捷入口：自动创建新会话并执行完整循环."""
        session_id = self.session.create()
        return self.run(session_id, user_text, model=model, ingress=ingress)

    def close(self: LoopEngine) -> None:
        """释放底层 LLM 客户端连接，幂等且 fail-open."""
        learning_plane = getattr(self, "learning_plane", None)
        stopper = getattr(learning_plane, "stop", None)
        if callable(stopper):
            try:
                stopper()
            except Exception as exc:  # noqa: BLE001 — 后台学习线程关闭失败不遮蔽主关闭
                logger.warning("Learning Plane 关闭失败（fail-open）: %s", exc)
        target = self.llm_pool if self.llm_pool is not None else self.llm
        closer = getattr(target, "close", None)
        if closer is None:
            return
        try:
            closer()
        except Exception as exc:  # noqa: BLE001 — 关闭失败 fail-open
            logger.warning("LLM 客户端关闭失败（fail-open）: %s", exc)







