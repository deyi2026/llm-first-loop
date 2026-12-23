"""Deliver one-shot wakes at the actual run admission boundary."""
from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from llm_loop.core import schedule_task_grant as task_grant
from llm_loop.core.scheduler import (
    WAKE_DEFERRED,
    ScheduleEntry,
    SchedulerThread,
    ScheduleStore,
    wake_goal_binding_state,
)
from llm_loop.timekeeping import system_local_now
from llm_loop.tools import v13_wake_eligibility as _v13_wake_eligibility

logger = logging.getLogger(__name__)


def _optional_facts(projection: Callable[..., str] | None, argument: Any) -> str:
    try:
        return projection(argument) if projection is not None else ""
    except Exception:  # noqa: BLE001 - optional facts do not own admission
        return ""


def _deployment_admission_refused(detail: str | None) -> bool:
    """Runner 的 not_started detail 以异常类型开头（见 runner._consume）。

    启动工件属于上一个部署代际的进程，会在任何 run 建立之前被
    cli_state_admission 拒绝（CliDeploymentAdmissionError: ... deployment_generation_changed）。
    这是「本进程已过期」，不是会话忙；调用方应释放 wake 属主让当前代进程接管。
    """
    text = str(detail or "")
    return text.startswith("CliDeploymentAdmissionError") or "deployment_generation_changed" in text


class ScheduleWakeDelivery:
    def __init__(
        self, store: ScheduleStore, runner: Any, *, data_dir: str,
        record_action: Callable[..., Any],
        goal_binding_resolver: Callable[..., Any] | None = None,
        restart_barrier: Callable[[], Any] | None = None,
        jobs_facts: Callable[[str], str] | None = None,
        subject_facts: Callable[[ScheduleEntry], str] | None = None,
        new_session: Callable[[], str] | None = None,
        workspace_root: str = "",
        wake_eligibility_facts: Callable[[str], Any] | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.data_dir = data_dir
        self.record_action = record_action
        self.goal_binding_resolver = goal_binding_resolver
        self.restart_barrier = restart_barrier
        self.jobs_facts = jobs_facts
        self.subject_facts = subject_facts
        # 常驻授权每次触发开新会话执行（设计 §5.3）；缺省回退原会话，保持可测。
        self.new_session = new_session
        self.workspace_root = workspace_root
        # V13 P0-5 candidate gate (default OFF): trusted signed-lease facts
        # resolver, injected by the assembler only. The delivery never locates
        # the authority root itself and never reads signature fields from the
        # entry payload, environment or model parameters.
        self.wake_eligibility_facts = wake_eligibility_facts

    def _degrade(self, entry: ScheduleEntry, reason: str) -> bool:
        # EVO-20261007-8057c39a 案2: 降级通知携带再锚定 payload——sid/原因之外
        # 补齐原始调度规格（触发时刻/重复参数/max_count），下一会话可据此
        # re-issue schedule，原计划不再随降级丢失。
        # EVO-20261130-a9b72cf9：降级必须留下 durable 槽位记录 + 载荷路径；
        # notify 投递失败不得当作「已通知」成功（fail-closed，返回 False 让
        # SchedulerThread 保留条目并 retry_later）。
        reanchor = {
            "sid": entry.sid,
            "session_id": entry.session_id,
            "reason": reason,
            "message": entry.message,
            "trigger_at": getattr(entry, "trigger_at", None),
            "repeat_interval": getattr(entry, "repeat_interval", None),
            "max_count": getattr(entry, "max_count", None),
        }
        try:
            payload_path = str(
                SchedulerThread._notify_via_interop(
                    entry,
                    data_dir=self.data_dir,
                    wake_degraded_reason=reason,
                    wake_degraded_payload=reanchor,
                )
                or ""
            )
        except Exception:  # noqa: BLE001 - 投递失败必须显式，不能静默消费授权
            logger.warning(
                "wake degrade notify failed sid=%s reason=%s",
                entry.sid, reason, exc_info=True,
            )
            self.record_action(
                "schedule.wake", "degraded_notify_failed",
                f"sid={entry.sid};reason={reason};prompt_chars=0;reanchor=1",
            )
            return False
        slot_record = self._record_degraded_slot(entry, reason, payload_path)
        self.record_action(
            "schedule.wake", "degraded_to_notify",
            f"sid={entry.sid};reason={reason};notify_chars={len(entry.message) + 7}"
            f";prompt_chars=0;reanchor=1;payload_path={payload_path or '-'}"
            f";slot_record={slot_record or '-'}",
        )
        return True

    def _record_degraded_slot(
        self, entry: ScheduleEntry, reason: str, payload_path: str
    ) -> str:
        """EVO-20261130-a9b72cf9 建议2：被降级的排程 effect 落 durable 槽位记录.

        下一班/用户可据此看到「哪个槽位未执行」，而不是靠人发现「没发」。
        写入失败不阻断降级主路径，但必须留审计 action（不得静默）。
        """
        record = {
            "ts": system_local_now().isoformat(),
            "sid": entry.sid,
            "session_id": entry.session_id,
            "effect_occurrence": max(0, int(getattr(entry, "count", 0) or 0)),
            "wake_fires_used": int(getattr(entry, "wake_fires_used", 0) or 0),
            "reason": reason,
            "trigger_at": getattr(entry, "trigger_at", None),
            "message_chars": len(entry.message or ""),
            "payload_path": payload_path,
            "executed": False,
        }
        path = Path(self.data_dir).expanduser().resolve() / "schedule_wake_degraded.jsonl"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            return str(path)
        except OSError:
            logger.warning(
                "write degraded slot record failed sid=%s", entry.sid, exc_info=True
            )
            self.record_action(
                "schedule.wake", "degraded_slot_record_failed",
                f"sid={entry.sid};reason={reason}",
            )
            return ""

    def _defer(
        self, entry: ScheduleEntry, reason: str, *, release_owner: bool = False
    ) -> object:
        result = self.store.defer_wake_retry(
            entry.sid,
            owner=entry.lease_owner,
            reason=reason,
            release_owner=release_owner,
        )
        if not result.present:
            return WAKE_DEFERRED
        if result.exhausted:
            return self._degrade(entry, reason + "_retry_cap")
        self.record_action(
            "schedule.wake", "deferred_retry",
            f"sid={entry.sid};reason={reason};retry_count={result.retry_count}"
            f";next_delay_s={result.next_delay_s:.0f}",
        )
        return WAKE_DEFERRED

    def _spawn_session(self, entry: ScheduleEntry) -> str:
        """每次触发开新会话：不占用原会话的 run 槽位，也不污染其上下文。

        审查边距：会话是先分配后启动的，``runner.start`` 若被拒会留下空会话；
        这是可接受的审计残留（有 ``wake_child_session_id`` 指向），不回收以免误删
        并发写入的会话。
        """
        try:
            sid = str(self.new_session() if self.new_session is not None else "")
        except Exception:  # noqa: BLE001 - allocation failure is a transient deferral
            logger.warning("new session allocation failed sid=%s", entry.sid, exc_info=True)
            return ""
        if not sid:
            return ""
        try:
            self.store.note_wake_child(entry.sid, sid, owner=entry.lease_owner)
        except Exception:  # noqa: BLE001 - audit link is best-effort after allocation
            logger.warning("note_wake_child failed sid=%s child=%s", entry.sid, sid, exc_info=True)
        return sid

    def _admission_preflight(self, entry: ScheduleEntry) -> tuple[object | None, object, bool]:
        """准入前置检查；短路时返回 (结果, None, False)，放行时 (None, grant, standing)。"""
        if not entry.wake:
            SchedulerThread._notify_via_interop(entry, data_dir=self.data_dir)
            return True, None, False
        binding = wake_goal_binding_state(entry, self.goal_binding_resolver)
        if binding == "stale":
            self.store.cancel(entry.sid)
            self.record_action("schedule.wake", "goal_stale_noop", f"sid={entry.sid};prompt_chars=0")
            return WAKE_DEFERRED, None, False
        if binding == "unknown":
            return self._defer(entry, "goal_binding_unknown"), None, False
        grant = self.store.wake_grant(entry.sid)
        authority_state = self.store.authority_state(entry.sid)
        if task_grant.is_standing(entry) and authority_state in {
            "consumed", "expired", "invalid", "missing", "revoked",
        }:
            # 额度/有效期/签名任一失效：确定性降级为通知，不再退避重试（设计 §5.6）。
            return self._degrade(entry, task_grant.degrade_reason(authority_state)), None, False
        if grant is None and entry.wake_started_at <= 0:
            grant = self.store.recover_wake_grant(entry.sid)
        if grant is None or not entry.session_id:
            if entry.wake_started_at > 0 or authority_state in {"started", "revoked"} or (
                entry.wake_owner_pid == os.getpid() and authority_state != "pending"
            ):
                return self._degrade(entry, "grant_consumed_stale"), None, False
            # EVO-20261007-8057c39a 案1: grant 丢失且 ledger 恢复失败是确定性终态
            # (2026-10-07 双 sid 实证: 6 次退避 ~30 分钟无一自愈)。立即降级为
            # 通知并携带再锚定 payload,不再走瞬态退避路径。
            return self._degrade(entry, "grant_lost_owner_dead"), None, False
        if self.restart_barrier is not None:
            try:
                barrier = self.restart_barrier()
            except Exception:  # noqa: BLE001 - unreadable admission boundary cannot authorize a run
                return self._defer(entry, "restart_barrier_unavailable"), None, False
            if barrier is not None:
                return self._defer(entry, "service_restart_barrier"), None, False
        if not self.runner.enabled:
            return self._degrade(entry, "runner_disabled"), None, False
        standing = task_grant.is_standing(entry)
        r7_mismatch = (
            standing
            and entry.wake_workdir
            and self.workspace_root
            and os.path.realpath(entry.wake_workdir) != os.path.realpath(self.workspace_root)
        )
        if r7_mismatch and _v13_wake_eligibility.V13_WAKE_ELIGIBILITY_ENABLED:
            # V13 P0-5 (default OFF): when enabled, a standing wake whose
            # persisted binding fully matches the signed lease (same session,
            # goal, persisted task identity, lane worktree, unexpired,
            # unrevoked) may be honoured by THIS process even though the
            # runtime workspace differs — the precise R7 exemption for
            # task-isolated worktrees. Any gate rejection keeps the legacy
            # yield-to-capable-owner path below unchanged.
            exemption = self._v13_wake_gate(entry, standing=True)
            if exemption is None:
                self.record_action(
                    "schedule.wake", "v13_r7_precise_exemption",
                    f"sid={entry.sid};wake_workdir={entry.wake_workdir}"
                    f";runtime_workspace_root={self.workspace_root}",
                )
                r7_mismatch = False
        if r7_mismatch:
            # R7：授权时钉死工作目录；换了目录就是另一份代价函数，本进程不得代跑。
            # 同区多进程时工作区会随启动参数漂移（CLI 以临时 goal worktree 启动），
            # 抢到 claim 的未必是能兑现该目录的进程；直接降级通知会把「谁抢到
            # claim」变成随机故障——授权被消费掉、排程静默不执行（11-10~11-11
            # 连续三班次空跑）。改为退避让位：释放 lease、不消耗额度、不发通知，
            # 让同区能兑现该目录的进程接管；让位预算耗尽仍无人兑现才降级通知。
            # EVO-20261130-a9b72cf9：让位必须同时释放 wake_owner_pid，否则
            # claim_due 的 live_other_owner 检查会把能兑现的进程永久挡在门外
            # （2026-11-30 午班 6 次退避 23 分钟后 prompt_chars=0 降级即此因）。
            # 班位类任务首次 mismatch 即留可见告警，不等 23 分钟。
            if int(getattr(entry, "retry_count", 0) or 0) == 0:
                self.record_action(
                    "schedule.wake", "workdir_mismatch_alert",
                    f"sid={entry.sid};wake_workdir={entry.wake_workdir}"
                    f";runtime_workspace_root={self.workspace_root}"
                    ";action=yield_to_capable_owner",
                )
            return (
                self._defer(entry, "workdir_not_eligible_owner", release_owner=True),
                None,
                False,
            )
        if standing:
            previous = str(entry.wake_child_session_id or "")
            if previous:
                try:
                    busy = bool(self.runner.is_running(previous)) or bool(
                        self.runner.is_sync_active(previous)
                    )
                except Exception:  # noqa: BLE001 - uncertainty must not start a concurrent fire
                    return self._defer(entry, "previous_fire_state_unknown"), None, False
                if busy:
                    # 上一轮还没跑完（RSI 迭代可能超过间隔）：不并发跑同一任务。
                    return self._defer(entry, "previous_fire_running"), None, False
        v13_gate = self._v13_wake_gate(entry, standing=standing)
        if v13_gate is not None:
            return v13_gate, None, False
        return None, grant, standing

    def _v13_wake_gate(self, entry: ScheduleEntry, *, standing: bool) -> object | None:
        """V13 P0-5 candidate wake eligibility gate (default OFF).

        DESIGN-20261206-LFL-V13 §13.1(3): shadow first; enabling is a trusted
        Host installation decision, never a code-local default. OFF keeps the
        legacy admission path byte-identical. ON is fail-closed: a missing,
        raising or empty facts resolver defers the wake instead of authorizing
        it. Signed fields come only from the injected resolver (assembler
        wires ``RootOwnedTaskAuthority.discover_for_session``); they are never
        taken from the entry payload, environment or model parameters. The
        legacy R7 workdir check above remains independent; the only override
        is the explicit precise-exemption branch above (ON only).

        Task identity (V13 contract): the entry-side task binding must come
        from the persisted schedule entry, bound at creation time by the
        registered creation path. ``ScheduleEntry.wake_task_id`` is that
        persisted column: the ``schedule`` tool writes it only from the
        runtime's real signed task context (never model parameters), the
        wake-authority ledger fixes it into the signed record at issue time,
        and ``_valid``/scope reject any later divergence. Entries without a
        persisted binding (legacy rows) fail closed with
        ``wake_task_binding_missing``. The signed lease's own task id is
        never echoed back as proof, and arbitrary ad-hoc entry attributes are
        not trusted signatures either.
        """
        if not _v13_wake_eligibility.V13_WAKE_ELIGIBILITY_ENABLED:
            return None
        resolver = self.wake_eligibility_facts
        if resolver is None:
            return self._defer(entry, "v13_facts_resolver_missing")
        try:
            claims = resolver(entry.session_id)
        except Exception:  # noqa: BLE001 - resolver failure cannot authorize a run
            return self._defer(entry, "v13_facts_resolver_error")
        if claims is None:
            # discover_for_session yields None for missing/revoked leases.
            return self._defer(entry, "v13_signature_lease_missing")
        try:
            # R9 patch c37fa5ad6489 P1-2a: everything after the resolver call
            # (claims iteration/attribute access/int(revision)/request build) is
            # the same untrusted contract surface — a contract-violating claims
            # object must defer (fail-closed), not raise out of the hot path.
            signed_projects = tuple(
                resource.identity
                for resource in claims.resources
                if resource.kind == "project"
            )
            claimed = entry.wake_workdir or self.workspace_root
            normalized_signed = {os.path.realpath(item) for item in signed_projects}
            workspace_kind = (
                "task_isolated"
                if claimed and os.path.realpath(claimed) in normalized_signed
                else "unknown"
            )
            entry_task_id = str(getattr(entry, "wake_task_id", "") or "")
            verdict = _v13_wake_eligibility.evaluate_wake_eligibility(
                _v13_wake_eligibility.WakeEligibilityRequest(
                    session_id=entry.session_id,
                    goal_id=entry.goal_id,
                    task_id=entry_task_id,
                    worktree=claimed,
                    wake_kind="standing" if standing else "task_once",
                    signed_lease_present=True,
                    signed_owner_session_id=claims.owner_session_id,
                    signed_goal_id=claims.goal_id,
                    signed_task_id=claims.task_id,
                    signed_worktrees=signed_projects,
                    lease_not_after=claims.expires_at,
                    workspace_kind=workspace_kind,
                    signed_lease_revision=int(claims.revision),
                    entry_revision=(
                        int(getattr(entry, "wake_lease_revision", 0) or 0) or None
                    ),
                ),
                now=system_local_now(),
            )
        except Exception:  # noqa: BLE001 - contract violation cannot authorize a run
            return self._defer(entry, "v13_wake_gate_contract_violation")
        if not verdict.eligible:
            return self._defer(entry, f"v13_wake_rejected:{verdict.reason_code}")
        return None

    def _v13_reverify_before_admission(
        self, entry: ScheduleEntry, *, standing: bool,
    ) -> str | None:
        """Re-run the full V13 gate at the real run-admission boundary.

        排队等待真实 run 槽位期间，签名可能被撤销、过期或目标漂移。admission
        复验失败返回原因（调用方 fail closed，不消费授权）；OFF 时恒为 None，
        现行行为不变。
        """
        if not _v13_wake_eligibility.V13_WAKE_ELIGIBILITY_ENABLED:
            return None
        return (
            "v13_signature_invalidated"
            if self._v13_wake_gate(entry, standing=standing) is not None
            else None
        )

    def __call__(self, entry: ScheduleEntry) -> object:
        short_circuit, grant, standing = self._admission_preflight(entry)
        if short_circuit is not None:
            return short_circuit
        target_session = entry.session_id
        if standing and task_grant.dispatch(entry) == task_grant.DISPATCH_NEW_SESSION:
            if _v13_wake_eligibility.V13_WAKE_ELIGIBILITY_ENABLED:
                # A signed task lease binds the owner session only. A spawned
                # new session is a different principal and must not inherit
                # the signed permission; fail closed without spawning and
                # without consuming the standing grant.
                return self._defer(entry, "v13_new_session_not_signed")
            target_session = self._spawn_session(entry)
            if not target_session:
                return self._defer(entry, "new_session_unavailable")
        if standing:
            prompt = task_grant.prompt_header(entry) + "\n" + entry.message
        else:
            prompt = f"[定时续跑·先前真人授权的程序委派·非新真人输入] {entry.message}"
        for facts in (
            _optional_facts(self.jobs_facts, entry.session_id),
            _optional_facts(self.subject_facts, entry),
        ):
            if facts:
                prompt += "\n" + facts
        admitted = threading.Event()

        def on_acquired(_session: Any) -> None:
            # Re-check lifecycle after a queued worker actually acquires the run.
            if wake_goal_binding_state(entry, self.goal_binding_resolver) not in {"active", "unbound"}:
                raise ValueError("wake Goal changed before admission")
            reverify = self._v13_reverify_before_admission(entry, standing=standing)
            if reverify:
                # Signature revoked/expired or target drifted while queued:
                # fail closed at the real admission boundary without
                # consuming the grant (same non-consumption semantics as the
                # Goal-change rejection above).
                raise ValueError("wake signature invalidated before admission")
            self.store.note_wake_started(entry.sid, owner=entry.lease_owner)
            admitted.set()
            self.store.mark_triggered(entry.sid, owner=entry.lease_owner)
            started_session = getattr(_session, "session_id", "") or target_session
            self.record_action(
                "schedule.wake", "started",
                f"sid={entry.sid};session={started_session};delegated=1"
                + (f";mode={task_grant.MODE_RECURRING};fire={entry.wake_fires_used + 1}" if standing else ""),
            )

        def terminal(status: str, detail: str | None) -> None:
            if admitted.is_set():
                return
            if status == "not_started" and _deployment_admission_refused(detail):
                # 本进程的启动代际已被新发布取代：run 在准入前被
                # cli_state_admission 拒绝（CliDeploymentAdmissionError）。
                # 这不是「会话忙」，更不能让过期的属主继续占着 wake_owner_pid——
                # 释放属主，让能兑现当前代的进程（新 web）在下一 tick 接管。
                outcome = self._defer(
                    entry, "deployment_admission_refused", release_owner=True
                )
                if outcome is True:
                    self.store.mark_triggered(entry.sid)
                return
            reason = "session_busy" if status == "not_started" else "runner_admission_failed"
            outcome = self._defer(entry, reason)
            if outcome is True:
                self.store.mark_triggered(entry.sid)

        # Set queued while retaining the claim; a local handle is not a started run.
        self.store.note_wake_waiting(entry.sid, "awaiting_run_admission")
        try:
            handle, _queue = self.runner.start(
                target_session, prompt, ingress=grant,
                before_start=on_acquired, terminal_callback=terminal,
            )
        except Exception:  # noqa: BLE001 - start rejection retains the unconsumed wake
            logger.warning("wake admission rejected sid=%s", entry.sid, exc_info=True)
            return self._defer(entry, "runner_admission_failed")
        if handle is None:
            busy = self.runner.is_running(entry.session_id) or self.runner.is_sync_active(entry.session_id)
            return self._defer(entry, "session_busy" if busy else "runner_unavailable")
        # Callback acknowledges only after real admission. Cross-process busy/error
        # callbacks requeue without setting started or spending the one-shot grant.
        return WAKE_DEFERRED
