"""排队消息恢复语义服务端化（SPEC-20260923-queue-recovery-server-owned）.

事故（2026-09-22 13:27 → 09-23 07:0x）：消息在重启窗口被持久化排队并承诺
"恢复后自动继续"，但承诺的承载是浏览器派发循环——服务重启后循环死亡，承诺
失效；取消后的项连刷新也无法续。

- **A（兜底派发）**：常驻巡检——会话空闲且存在到期 queued 项（项龄超过
  阈值，避让浏览器正常领取窗口）时，服务端经同一 ``dispatch_claim`` 原子
  FIFO 认领并按 schedule-wake 同构路径无头执行该轮。浏览器与服务端竞争
  认领天然单赢家；屏障期不派发（§8.2-2 语义零变化）；领取后无法启动则
  回滚 queued（与浏览器领取方义务一致）。
- **B（恢复重排）**：barrier 窗口入队带 ``origin=barrier_window`` 机械
  标记；非 user 取消的此类项在恢复期以**新项**重排（origin=recovery_requeue，
  原终态不改写——诚实溯源，learning journal crash_recovered 先例同构）。

机械边界（治理对照）：两案均为恢复语义管道（消息必达，agency 放大），
无语义裁决门；不解析任何文本内容。
"""

from __future__ import annotations

import logging
import queue as _queue
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from llm_loop.core.loop.runner import WorkspaceAdmissionBusyError
from llm_loop.runtime.admission_barrier import task_admission_barrier
from llm_loop.web.human_turn_queue import (
    YIELD_CONTINUATION_ORIGIN,
    HumanTurnQueue,
)
from llm_loop.workspace.store import WorkspaceChangedError

if TYPE_CHECKING:  # pragma: no cover - 类型-only import
    from llm_loop.core.loop.engine import LoopEngine

logger = logging.getLogger(__name__)

# V12-B5：派发前拒绝的终态原因（降级后不再自动重查，需人工处置）
_CONTINUATION_FINAL_REASONS = frozenset(
    {
        "yield_continuation_run_cancelled",
        "yield_continuation_ingress_channel_mismatch",
        "yield_continuation_task_budget_revoked",
        "yield_continuation_round_budget_exhausted",
        "yield_continuation_already_continued",
        "yield_continuation_superseded_by_new_ingress",
        "yield_continuation_handoff_changed",
        "yield_continuation_no_handoff",
        "yield_continuation_claim_facts_changed",
    }
)
# V12-B6：过载旧账本条目永不可派发（唯一可派发权威 = run.yield_handoff 接续项）。
_OVERLOAD_OBSERVATION_ORIGINS = frozenset(
    {"overload_handoff", "overload_direct_observation"}
)

_TICK_S = 15.0
_MIN_AGE_S = 60.0
_WAKE_MAX = 64  # 事件唤醒队列上限（有界：满则丢弃，tick 兜底，不放大生产者）
_BACKOFF_BASE_S = 60.0  # A05 单目标连续失败退避基数（有界指数）
_BACKOFF_CAP_S = 600.0  # A05 退避上限，保证最终重试可达
_REQUEUE_MAX_AGE_S = 86400.0  # 恢复重排只看最近 24h 的取消项（有界）
# V12-B5：接续判据候选会话窗口与每 tick 上限（有界，不扫全盘会话）
_CONTINUATION_SCAN_WINDOW_S = 86400.0
_CONTINUATION_SCAN_MAX = 20
_CONTINUATION_RECHECK_S = 300.0  # 无新账本活动时的有界重查窗口（不紧轮询）
# V12-B6：账本内**长等待/久未活动**的会话不得因观察窗口过期而静默丢失——
# 超出 24h 窗口的账本会话进入慢速有界巡检（每 tick 少量、轮转游标、小时级重查）。
_CONTINUATION_STALE_SCAN_MAX = 5
_CONTINUATION_STALE_RECHECK_S = 3600.0
# starting 动作延迟核验复用同一 bounded tick（每 10s 最多扫一次，避免每 tick
# 读全部 action 文件；不影响 tick 内其它恢复步骤）。
_SERVICE_RECONCILE_INTERVAL_S = 10.0
# stale claim 触发阈值：略大于 HumanTurnQueue.CLAIM_TIMEOUT_S（60s），
# 避免在 reaper 判定窗口内无谓触发 dispatch_claim。
_STALE_CLAIM_S = 75.0


def reconcile_served_escalation_resumes(
    hq: HumanTurnQueue,
    *,
    audit_dir: Any,
    repo_root: str,
    max_items: int = 8,
) -> int:
    """审批接续通知「已生效」机械对账（Owner 2026-12-12 03:08 P0，TASK-e45cd68b-008）。

    对 queued 的 escalation_resume 逐条按真实执行回执机械对账（judge 在
    ``escalation.verify_receipt_served_fact``：request approved + verify_receipts
    scope=merge PASS + lane head 可达 main）：全部成立 → 直接落 served 终态（退出
    待发队列，不等 FIFO 队首、不等模型逐条消费）。账本不可读/签名不可核/未合并 →
    保持 queued（HOLD 语义：不误取消、不误生效）；已生效幂等不重复处置。有界：
    单次探测尝试与 settle 合计至多 max_items 条（held/未成立条目不得单 tick
    无限重探放大 shared tick），剩余由下一 tick 收敛（不漏不重）。
    """
    from llm_loop.tools.escalation import verify_receipt_served_fact
    from llm_loop.web.human_turn_queue import ESCALATION_RESUME_ORIGIN

    if not repo_root:
        return 0
    settled = 0
    probed = 0
    for it in hq.snapshot_items():
        if settled >= max_items or probed >= max_items:
            break
        if it.get("origin") != ESCALATION_RESUME_ORIGIN or it.get("status") != "queued":
            continue
        rid = str(it.get("origin_operation_id") or "")
        if not rid:
            continue
        probed += 1  # 探测尝试与 settle 同受 max_items 约束，防 held 条目逐 tick 重探放大
        fact = verify_receipt_served_fact(rid, audit_dir=str(audit_dir), repo_root=repo_root)
        if fact.get("verdict") != "served":
            # held/unreadable：保持 queued，不误处置（HOLD 语义与领取闸一致）。
            continue
        receipt = hq.settle_escalation_resume_served(
            str(it.get("queue_id") or ""),
            expected_request_id=rid,
            receipt_id=str(fact.get("receipt_id") or ""),
            served_evidence=str(fact.get("evidence") or ""),
            served_by="tick_reconciliation",
            now=time.time(),
        )
        if receipt.get("applied"):
            settled += 1
            logger.info(
                "escalation resume served: qid=%s rid=%s receipt=%s",
                str(it.get("queue_id") or ""),
                rid[:24],
                str(fact.get("receipt_id") or "")[:64],
            )
    return settled


def recovery_requeue(
    hq: HumanTurnQueue,
    *,
    now: float | None = None,
    max_age_s: float = _REQUEUE_MAX_AGE_S,
) -> list[dict[str, Any]]:
    """B：恢复重排——非 user 取消的 barrier 窗口项以新项复活.

    只认机械标记（origin=barrier_window 且 cancelled_by≠user）；原终态记录
    不改写；新项携带 recovery_requeue 溯源与原操作号。
    """
    ts = now if now is not None else time.time()
    requeued: list[dict[str, Any]] = []
    for it in hq.snapshot_items():
        if it.get("status") != "cancelled":
            continue
        if it.get("origin") != "barrier_window":
            continue
        if str(it.get("cancelled_by") or "system") == "user":
            continue
        terminal_at = float(it.get("terminal_at") or 0)
        if terminal_at and ts - terminal_at > max_age_s:
            continue
        fresh = hq.enqueue(
            str(it.get("session_id") or ""),
            str(it.get("message") or ""),
            attachments=list(it.get("attachments") or []),
            model=it.get("model"),
            model_change=bool(it.get("model_change")),
            reasoning_effort=it.get("reasoning_effort"),
            reasoning_mode=str(it.get("reasoning_mode") or "auto"),
            attachment_facts=list(it.get("attachment_facts") or []),
            origin="recovery_requeue",
            origin_operation_id=str(it.get("origin_operation_id") or ""),
        )
        requeued.append(fresh)
        logger.info(
            "queue recovery requeued: %s -> %s sid=%s origin_op=%s",
            it.get("queue_id"),
            fresh.get("queue_id"),
            str(it.get("session_id") or "")[:8],
            it.get("origin_operation_id"),
        )
    return requeued


class QueueServerFallback:
    """A：服务端兜底派发（常驻巡检线程；单实例，daemon）.

    与浏览器派发循环共存：同一 ``dispatch_claim`` 原子 FIFO，竞争单赢家；
    服务端仅在项龄超过 ``min_age_s``（默认 60s）时参与，正常节奏完全
    归浏览器。屏障期（web_queue_dispatch 准入）整 tick 跳过。
    """

    def __init__(
        self,
        engine: LoopEngine,
        hq: HumanTurnQueue,
        *,
        tick_s: float = _TICK_S,
        min_age_s: float = _MIN_AGE_S,
        backoff_base_s: float = _BACKOFF_BASE_S,
        backoff_cap_s: float = _BACKOFF_CAP_S,
    ) -> None:
        self._engine = engine
        self._hq = hq
        self._tick_s = max(1.0, float(tick_s))
        self._min_age_s = max(0.0, float(min_age_s))
        self._backoff_base_s = max(0.0, float(backoff_base_s))
        self._backoff_cap_s = max(1.0, float(backoff_cap_s))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # M1 事件唤醒（SA-M1M3-20261125-1236）：入队/run 终态等事件即时请求
        # 派发目标会话——正常空闲路径 P95 目标 ≤5s，15s tick + 60s min_age
        # 只保留为兜底（不再作为正常路径）。有界队列：满则丢弃（tick 兜底），
        # 不放大生产者。
        self._wake: _queue.Queue[str] = _queue.Queue(maxsize=_WAKE_MAX)
        self._plan_cursor = ""
        self._ci_cursor = ""
        # A05 单目标失败隔离：连续启动失败 → 有界指数退避（不阻塞其他目标）；
        # 派发成功即解除；工作区切换竞态不计入失败（见 _execute_claimed）。
        self._fail_streak: dict[str, int] = {}
        # V12-B5：接续判据的有界重查游标（内存态；重启后按 durable 事实重新判据）
        self._continuation_observed_at: dict[str, float] = {}
        self._continuation_observed_ts: dict[str, float] = {}
        # V12-B6：慢速有界巡检的轮转游标（久未活动会话不因观察窗口过期而静默丢失）。
        self._continuation_stale_cursor: int = 0
        self._defer_until: dict[str, float] = {}
        self._service_reconcile_at: float = 0.0
        # 协助收件箱周期对账上次执行时刻（epoch s；60s 节流）
        self._help_reconcile_at: float = 0.0
        # M0 workspace/epoch 绑定（SA-RESUME-20261125）：派发身份=引擎工作区根
        # （engine.workspace_root，与 HumanTurnQueue 盖章同源）；缺省/空=测试
        # 注入或未显式指定 → 不启用绑定过滤（遗留行为不变）。
        # SA-SCOPE-HOTFIX-20261125：不再于构造时冻结——fallback 线程长寿，
        # workspace 切换后冻结值变成"历史工作区"导致错滤/漏派（实机
        # q_c8a77451fdfb 缺陷同类）。改由 _current_workspace_scope() 每次
        # 巡检/派发实时读取引擎当前态。

    def _current_workspace_scope(self) -> str | None:
        """当前可信派发身份（实时）：engine.workspace_root 非空即启用绑定
        过滤；空/未指定=遗留不过滤。每次调用重读，切换后即时生效。"""
        return str(getattr(self._engine, "workspace_root", "") or "") or None

    # ------------------------------------------------------------------ 生命周期

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="queue-server-fallback"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # 启动即执行一次 B 恢复重排（服务重启完成语义）
        try:
            revived = recovery_requeue(self._hq)
            if revived:
                logger.info("queue recovery requeue at startup: %d item(s)", len(revived))
        except Exception:  # noqa: BLE001 - 自愈：单次失败不退出
            logger.exception("queue recovery requeue failed at startup")
        # 二审 P1-2（SA-REVIEW-FIX-20261125）：全表巡检改为单调时钟绝对截止
        # ——事件只触发单目标直达，巡检无论 wake 多忙都按 deadline 有界执行。
        # 旧实现仅在 wake 空满 tick_s 后才 tick_once，持续 poke（每次 enqueue/
        # run 终态都会 poke）会令全表扫描无限饥饿：退避到期、唤醒队列满被丢
        # 弃、重启恢复的条目都可能永久滞留。
        next_full_scan_deadline = time.monotonic() + self._tick_s
        while not self._stop.is_set():
            sid: str | None = None
            try:
                remaining = max(0.0, next_full_scan_deadline - time.monotonic())
                sid = self._wake.get(timeout=min(remaining, self._tick_s))
            except _queue.Empty:
                pass
            if self._stop.is_set():
                break
            due_full_scan = time.monotonic() >= next_full_scan_deadline
            try:
                if sid == "":
                    # Human-confirmed plan intent is durable; wake the existing
                    # tick, never perform scheduling in the HTTP request.
                    self.tick_once()
                    next_full_scan_deadline = time.monotonic() + self._tick_s
                    due_full_scan = False
                elif sid is not None:
                    # M1 事件路径：已知目标确定性直达（R02/R08），不等 tick
                    # 与 min_age。
                    self._dispatch_session_now(sid)
                if due_full_scan:
                    self.tick_once()
                    next_full_scan_deadline = time.monotonic() + self._tick_s
            except Exception:  # noqa: BLE001 - 单次循环失败不退出
                logger.exception("queue server fallback cycle failed")

    def poke_plan(self) -> bool:
        """Best-effort wake; the durable Goal intent survives a full wake queue."""
        try:
            self._wake.put_nowait("")
            return True
        except _queue.Full:
            return False

    def poke_session(self, sid: str) -> bool:
        """M1 事件唤醒（R08 最小有界）：入队/run 终态等事件到达时请求立即
        派发该目标，不等 15s tick 与 60s min_age。

        有界：唤醒队列满则丢弃（tick 兜底），不放大生产者；失败不重试循环
        （退避由 _defer_until 既有 A05 隔离承担，busy 等竞态由下一事件或
        tick 兜底）。已知目标直达，不做全表扫描。
        """
        sid = str(sid or "")
        if not sid:
            return False
        try:
            self._wake.put_nowait(sid)
            return True
        except _queue.Full:
            logger.debug("queue fallback wake full, poke dropped: sid=%s", sid[:8])
            return False

    def _dispatch_session_now(self, sid: str) -> int:
        """事件直达单目标：跳过 min_age（事件语义=刚入队/刚空闲），保留屏障/
        liveness/A05 退避/epoch 守卫与 scope 裁决（与 tick 同一原子路径）.
        """
        runner = getattr(self._engine, "runner", None)
        if runner is None or not getattr(runner, "enabled", True):
            return 0
        settings = getattr(self._engine, "settings", None)
        data_dir = str(getattr(settings, "data_dir", "./data"))
        # §8.2-2 零变化：屏障期不派发（领取只会再被屏障拒绝）
        if task_admission_barrier(data_dir, "web_queue_dispatch") is not None:
            return 0
        now = time.time()
        defer_until = self._defer_until.get(sid)
        if defer_until is not None and now < defer_until:
            return 0  # A05 退避中：不放大失败目标（tick 到期后自然重试）
        try:
            if runner.is_running(sid) or runner.is_sync_active(sid):
                return 0  # 会话忙：条目留队，待 run 终态事件再唤醒
        except Exception:  # noqa: BLE001 - one target probe must not stall others
            logger.exception("queue fallback liveness probe failed: sid=%s", sid[:8])
            return 0
        try:  # 跨进程整 run 锁活跃：仍留队列队，不触发 start/失败退避
            from llm_loop.introspection.session_wake import probe_run_lock

            if probe_run_lock(data_dir, sid) == "active":
                return 0
        except Exception:  # noqa: BLE001 - 探测不可用不阻断既有 liveness 路径
            logger.debug("queue fallback run-lock probe failed: sid=%s", sid[:8])
        tick_epoch = getattr(self._engine, "_workspace_epoch", None)
        claimed = self._hq.dispatch_claim(
            sid,
            claimed_by="server-fallback",
            expected_workspace_scope=self._current_workspace_scope(),
        )
        if not claimed:
            return 0  # 队首在途/scope HOLD/他人赢（正常收敛）
        return self._execute_claimed(
            runner, sid, claimed, expected_workspace_epoch=tick_epoch
        )

    # ------------------------------------------------------- A05 目标失败隔离

    def _record_start_failure(self, sid: str) -> None:
        streak = self._fail_streak.get(sid, 0) + 1
        self._fail_streak[sid] = streak
        delay = min(self._backoff_base_s * (2 ** (streak - 1)), self._backoff_cap_s)
        self._defer_until[sid] = time.time() + delay
        logger.warning(
            "queue fallback start failure defer: sid=%s streak=%d defer_s=%.0f",
            sid[:8],
            streak,
            delay,
        )

    def quarantine_status(self) -> dict[str, dict[str, float | int]]:
        """A05 可查询隔离面：单目标连续失败计数与退避到期（无退避目标不出现）."""
        now = time.time()
        return {
            sid: {
                "fail_streak": int(self._fail_streak.get(sid, 0)),
                "defer_until": until,
                "deferred_s": max(0.0, until - now),
            }
            for sid, until in self._defer_until.items()
        }

    # ------------------------------------------------------------------ 巡检

    _HELP_RECONCILE_INTERVAL_S = 60.0

    def _reconcile_help_inbox_once(self, data_dir: str) -> None:
        """周期对账协助收件箱（60s 节流）：终态 Goal/Lane 关联与超 TTL 的 pending 自动收口。"""
        now = time.time()
        if now < self._help_reconcile_at:
            return
        self._help_reconcile_at = now + self._HELP_RECONCILE_INTERVAL_S
        try:
            from llm_loop.introspection.help_reconcile import reconcile_help_inbox

            result = reconcile_help_inbox(Path(data_dir) / "audit")
            if result.get("settled"):
                logger.info(
                    "help inbox reconciled: settled=%s closed=%s expired=%s",
                    result.get("settled"), result.get("closed"), result.get("expired"),
                )
        except Exception:  # noqa: BLE001 — 单次对账失败不退出主巡检，下一周期重试
            logger.exception("help inbox reconciliation held")

    def tick_once(self) -> int:
        """单次巡检：回收孤儿插话项、认领并执行到期 queued 项；返回本轮启动的 run 数."""
        settings = getattr(self._engine, "settings", None)
        # starting 动作延迟核验（不依赖 runner 是否启用；复用同一 bounded tick）。
        self._reconcile_service_control_starting(settings)
        runner = getattr(self._engine, "runner", None)
        if runner is None or not getattr(runner, "enabled", True):
            return 0
        # 孤儿回收在屏障检查之前：回滚≠派发（不启动 run），与 _load() 重启
        # 恢复同构；屏障只约束 dispatch 领取（§8.2-2）。
        self._reap_orphan_interjects(runner)
        data_dir = str(getattr(settings, "data_dir", "./data"))
        # §8.2-2 零变化：屏障期不派发（领取只会再被屏障拒绝）
        if task_admission_barrier(data_dir, "web_queue_dispatch") is not None:
            return 0

        # 协助收件箱周期对账：Goal/Lane 收口与 TTL 超时后自动清除陈旧 pending 计数。
        # 先对账再巡查（F9-6）：避免已终态/将过期的 pending 先被唤醒一次再被收口。
        # 仅当宿主显式给出 data_dir 才执行：测试替身缺省 "./data" 不得触碰真实收件箱。
        if getattr(settings, "data_dir", None):
            self._reconcile_help_inbox_once(data_dir)

        # 心跳巡查：补发 pending 的 help_request(wake=true)（初始忙/服务不可达/
        # 错过事件时由同一 bounded tick 按节流重试；护栏仍在 session_wake 内强制）。
        # 有界预算：短超时 + 总耗时上限，单个 tick 不被慢端口拖住。
        try:
            from llm_loop.introspection.session_wake import patrol_pending_help_wakes

            patrol_pending_help_wakes(data_dir, timeout_s=2.0, time_budget_s=5.0)
        except Exception:  # noqa: BLE001 — 单次巡查失败不退出主巡检，下一 tick 重试
            logger.exception("help wake patrol held")

        self._settle_ci_waits(settings)
        # V12-B6：先观测化过载旧账本条目（唯一可派发权威 = run.yield_handoff 接续项），
        # 再建立/提升接续项，最后有界收口未消费凭据（撤销）。
        self._settle_overload_handoffs(settings)
        self._settle_yield_continuations(settings)
        self._settle_autonomy_crash_recovery(settings)
        self._establish_direct_handoffs(settings)
        self._reconcile_continuation_claims()
        self._settle_approval_resumes(settings)
        # Owner 2026-12-12 03:08 P0（TASK-e45cd68b-008）：审批接续通知「已生效」机械
        # 对账——已合并的唤醒提示立即退出待发队列，不等队首让位、不等模型逐条消费。
        try:
            self._reconcile_served_escalation_resumes(settings)
        except Exception:  # noqa: BLE001 — 单次对账失败不退出循环，下一 tick 重试
            logger.exception("escalation resume served reconciliation held")
        # Reuse this bounded tick; no new planner loop or model call.
        from llm_loop.web.plan_dispatch import settle_pending_plans
        try:
            self._plan_cursor = settle_pending_plans(self._engine,self._hq,self.poke_session,cursor=self._plan_cursor)
        except (OSError,RuntimeError,ValueError):
            logger.exception("confirmed plan recovery held")
        from llm_loop.web.plan_dispatch import settle_coordination_cases
        try:
            settle_coordination_cases(self._engine, self._hq, self.poke_session)
        except (OSError, RuntimeError, ValueError):
            logger.exception("coordination case inspection held")
        now = time.time()
        # M1（SA-M1M3-20261125-1236）：tick 与事件路径共用 _dispatch_session_now
        # ——同一原子裁决（屏障/liveness/A05 退避/epoch 守卫/scope 队首阻断，
        # M0 SA-RESUME-20261125 语义原样），消除双路径漂移；min_age 由
        # _due_sessions 过滤，tick 兜底节奏不变。
        started = 0
        for sid, _oldest in self._due_sessions(now):
            started += self._dispatch_session_now(sid)
        return started

    def _reconcile_service_control_starting(self, settings: Any) -> None:
        """starting 动作延迟核验对账（复用同一 bounded tick，无新循环）.

        只在 actions 目录存在且达到节流间隔时扫描；核验器只读 manifest/心跳/
        web 健康端点，全部通过经标准 update_action 落 succeeded + 释放屏障。
        """
        now = time.time()
        if now - self._service_reconcile_at < _SERVICE_RECONCILE_INTERVAL_S:
            return
        self._service_reconcile_at = now
        from pathlib import Path

        if settings is None:
            return
        raw_data_dir = str(getattr(settings, "data_dir", "") or "").strip()
        if not raw_data_dir:
            return
        data_dir = Path(raw_data_dir)
        if not (data_dir / "runtime" / "service-control-actions").is_dir():
            return
        from llm_loop.runtime.service_control import (
            ManagedServiceDeploymentStore,
            reconcile_starting_actions,
        )

        try:
            results = reconcile_starting_actions(ManagedServiceDeploymentStore(data_dir))
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环，下一 tick 重试
            logger.exception("service-control starting reconciliation held")
            return
        for result in results:
            if result.get("status") == "succeeded":
                logger.info(
                    "service-control starting reconciled: action_id=%s services=%s",
                    result.get("action_id"),
                    ",".join(str(s) for s in (result.get("services") or [])),
                )

    def _establish_direct_handoffs(self, settings: Any) -> None:
        """普通直接发送（无 queue_id）事故入口的判据（复用同一 bounded tick）。

        只读判据在 overload_handoff.authoritative_fact_verdict（V12-529-B4：只采信
        权威 overload.exhausted 事实；机械判据仅作诊断）；通过才原子建立唯一交接项；
        任一事实缺失/错配/不可读一律不建立（零副作用），不重放原消息、不伪造 claim、
        不信任客户端 ID。
        """
        del settings  # 事实源是 engine 事件流；settings 仅保持与相邻 tick 步骤同形
        from llm_loop.web.overload_handoff import establish_direct_handoffs

        event_store = getattr(self._engine, "_event_store", None)
        try:
            for row in establish_direct_handoffs(self._hq, event_store=event_store):
                if row.get("decision") == "establish" and row.get("applied"):
                    logger.info(
                        "direct overload handoff established: sid=%s qid=%s handoff=%s",
                        str(row.get("session_id") or "")[:8],
                        row.get("queue_id"),
                        row.get("handoff_id"),
                    )
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环，下一 tick 重试
            logger.exception("direct overload handoff establishment held")

    def _settle_approval_resumes(self, settings: Any) -> None:
        """审批→接续的重启恢复补扫（复用同一 bounded tick，无新循环/账本）。

        候选仅限受管等待登记（原 Goal/代次/工作区快照）且各类凭证仍有效的
        approved；唤醒经单一可信 helper（resume_enqueue_once：来源 Goal
        active + owner 未切换 + 队列幂等），拒绝/过期/签名不可核/owner 切换
        均 held 不入队。唤醒消息不含执行授权，不得自动消费一次性令牌或
        重放原命令。
        """
        from pathlib import Path

        from llm_loop.tools.escalation import EscalationStore, resume_enqueue_once

        audit_dir = Path(str(getattr(settings, "data_dir", "./data"))) / "audit"
        path = audit_dir / "escalation_requests.json"
        if not path.is_file():
            return
        store = EscalationStore(str(path))
        for rec in store.pending_resumes():
            result = resume_enqueue_once(store, self._hq, rec, audit_dir=str(audit_dir))
            if result == "enqueued":
                self.poke_session(str(rec.get("session_id") or ""))  # 仅首投唤醒

    # Owner 2026-12-12 03:08 P0（TASK-e45cd68b-008）：已生效对账每 tick 有界上限
    #（防大批量时单 tick 放大；剩余条目下一 tick 继续收敛，不漏不重）。
    _ESCALATION_SERVE_MAX_PER_TICK = 8

    def _reconcile_served_escalation_resumes(self, settings: Any) -> int:
        """审批接续通知「已生效」机械对账（复用同一 bounded tick，无新循环/账本）。"""
        from pathlib import Path

        return reconcile_served_escalation_resumes(
            self._hq,
            audit_dir=Path(str(getattr(settings, "data_dir", "./data"))) / "audit",
            repo_root=str(self._current_workspace_scope() or ""),
            max_items=self._ESCALATION_SERVE_MAX_PER_TICK,
        )

    def _settle_ci_waits(self, settings: Any) -> None:
        # Disabled role or absent token revokes future automatic continuation.
        if (getattr(settings, "coordinator_light_role", "") not in {"worker", "orchestrator"}
                or not getattr(settings, "coordinator_light_token", "")):
            return
        from llm_loop.tools.builtin.job_registry import JobRegistry
        from llm_loop.web.coordinator_ci import settle_pending_ci

        owners, self._ci_cursor = settle_pending_ci(
            self._hq, JobRegistry.instance(), self._current_workspace_scope() or "", cursor=self._ci_cursor,
        )
        for sid in owners:
            self.poke_session(sid)

    def _audit_dir(self) -> Any:
        """授权账本目录：与引擎/工具侧同源（corrections.audit_dir），缺省回退 data/audit。"""

        from pathlib import Path

        corrections = getattr(self._engine, "corrections", None)
        audit = getattr(corrections, "audit_dir", None)
        if audit:
            return Path(str(audit))
        settings = getattr(self._engine, "settings", None)
        return Path(str(getattr(settings, "data_dir", "./data"))) / "audit"

    def _autonomy_mandate_probe(self) -> Any:
        """自主授权当前是否活动的只读探针（供接续判据；异常即未知→拒绝）。"""

        from llm_loop.web.autonomy_runtime import probe

        def _probe(session_id: str, goal_id: str) -> Any:
            return probe(self._audit_dir(), self._hq, session_id, goal_id)

        return _probe

    def _coordinator_authorization_active(self) -> bool:
        """coordinator_light 授权是否仍在（角色 + 令牌）；仅作判据输入，不产生副作用。"""
        settings = getattr(self._engine, "settings", None)
        role = str(getattr(settings, "coordinator_light_role", "") or "")
        token = str(getattr(settings, "coordinator_light_token", "") or "")
        return role in {"worker", "orchestrator"} and bool(token)

    def _settle_overload_handoffs(self, settings: Any) -> None:
        """过载账本条目的观测化/绑定（复用同一 bounded tick；无新循环/账本/紧轮询）。

        V12-B6（D8 §4.2）：过载恢复统一以 ``run.yield_handoff`` 接续项为唯一可派发项；
        本步骤把旧过载条目标记为只读观测并与权威 handoff 绑定，**绝不**提升为 queued、
        **绝不**走普通 ``runner.start``。绑定/无 handoff/事实不可读都只是观测态。
        """

        from pathlib import Path

        from llm_loop.web.overload_handoff import promote_due_handoffs

        audit_dir = str(Path(str(getattr(settings, "data_dir", "./data"))) / "audit")
        try:
            settled = promote_due_handoffs(
                self._hq,
                event_store=getattr(self._engine, "_event_store", None),
                audit_dir=audit_dir,
                authorization_probe=self._coordinator_authorization_active,
                now=time.time(),
            )
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环，下一 tick 重试
            logger.exception("overload handoff settlement held")
            return
        for row in settled:
            if row.get("applied"):
                logger.info(
                    "overload handoff observed: sid=%s qid=%s reason=%s bound=%s",
                    str(row.get("session_id") or "")[:8],
                    row.get("queue_id"),
                    row.get("reason_code"),
                    row.get("bound_handoff_seq"),
                )

    def _reconcile_continuation_claims(self) -> None:
        """有界收口：已签发但未被消费的接续凭据一律撤销（幂等、跨重启）。"""

        from llm_loop.web.yield_continuation import reconcile_continuation_claims

        try:
            for row in reconcile_continuation_claims(self._hq, engine=self._engine):
                logger.info(
                    "continuation claim reconciled: qid=%s state=%s applied=%s",
                    row.get("queue_id"),
                    row.get("state"),
                    row.get("applied"),
                )
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环，下一 tick 重试
            logger.exception("continuation claim reconciliation held")

    def _continuation_candidate_sessions(self, now: float) -> list[str]:
        """接续判据的候选会话（只读、有界）：账本内出现过的会话，分两层巡检。

        不扫全盘会话目录、不新建索引；候选 = 账本条目（含直接发送观察项）的会话。

        - **近期层**：最近 ``_CONTINUATION_SCAN_WINDOW_S`` 内有账本活动的会话，按最近
          活动时间倒序，最多 ``_CONTINUATION_SCAN_MAX`` 个；无新账本活动且未到
          ``_CONTINUATION_RECHECK_S`` 窗口时本轮跳过（不重复读事件流、不紧轮询）。
        - **慢速层（V12-B6）**：账本内**久未活动**（超出 24h 窗口）的会话不得因观察
          窗口过期而静默丢失——按轮转游标每 tick 取最多 ``_CONTINUATION_STALE_SCAN_MAX``
          个、小时级重查。重启后游标归零，按 durable 账本重新覆盖（无内存态依赖）。
        """

        newest: dict[str, float] = {}
        stale: dict[str, float] = {}
        for it in self._hq.snapshot_items():
            sid = str(it.get("session_id") or "")
            if not sid:
                continue
            ts = float(it.get("terminal_at") or it.get("created_at") or 0)
            if ts and now - ts > _CONTINUATION_SCAN_WINDOW_S:
                if ts > stale.get(sid, 0.0):
                    stale[sid] = ts
                continue
            if ts > newest.get(sid, 0.0):
                newest[sid] = ts
        out: list[str] = []
        for sid, ts in sorted(newest.items(), key=lambda kv: kv[1], reverse=True):
            last_at = self._continuation_observed_at.get(sid, 0.0)
            last_ts = self._continuation_observed_ts.get(sid, 0.0)
            if last_at and now - last_at < _CONTINUATION_RECHECK_S and ts <= last_ts:
                continue  # 无新账本活动且未到有界重查窗口
            out.append(sid)
            if len(out) >= _CONTINUATION_SCAN_MAX:
                break
        # 自主授权会话：重启后账本里可能还没有任何队列项，仍必须被巡检到。
        try:
            from llm_loop.core.autonomy_mandate import AutonomyMandateStore
            from llm_loop.introspection.goal import GoalStore

            ledger = AutonomyMandateStore(self._audit_dir())
            for record in ledger.list_active():
                sid = str(record.get("session_id") or "")
                goal = GoalStore(self._audit_dir()).get(record["goal_id"])
                if goal and goal.get("status") != "active":
                    ledger.reconcile(goal, generation=GoalStore.generation_of(goal))
                    continue
                if record.get("paused"):
                    continue
                if sid and sid not in out:
                    out.append(sid)
        except Exception:  # noqa: BLE001 — 授权账本不可读即不扩大候选
            logger.warning("autonomy mandate candidate scan held", exc_info=True)
        # 慢速层：轮转游标 + 小时级重查（久未活动会话不静默丢失）。
        stale_order = [sid for sid, _ts in sorted(stale.items(), key=lambda kv: kv[1])]
        if stale_order:
            start = int(self._continuation_stale_cursor) % len(stale_order)
            taken = 0
            for offset in range(len(stale_order)):
                sid = stale_order[(start + offset) % len(stale_order)]
                last_at = self._continuation_observed_at.get(sid, 0.0)
                if last_at and now - last_at < _CONTINUATION_STALE_RECHECK_S:
                    continue
                if sid not in out:
                    out.append(sid)
                taken += 1
                if taken >= _CONTINUATION_STALE_SCAN_MAX:
                    break
            self._continuation_stale_cursor = (start + max(taken, 1)) % len(stale_order)
        return out

    def _settle_yield_continuations(self, settings: Any) -> None:
        """安全让出 / 已结算截断的统一接续（复用同一 bounded tick；无新循环/账本）。

        只读判据在 yield_continuation.yield_fact_verdict（只采信 D 侧 durable
        ``run.yield_handoff`` 事实）；通过才建立唯一接续项并 CAS 提升为 queued，
        随后按既有 server-fallback 路径派发，派发瞬间才签发可核验凭据。
        HOLD 项按 recheck_at 有界重查，终态 HOLD 不再自动重查（需人工）。
        """
        del settings  # 事实源是 engine 事件流；settings 仅保持与相邻 tick 步骤同形
        from llm_loop.web.yield_continuation import (
            promote_due_continuations,
            record_yield_continuation,
        )

        event_store = getattr(self._engine, "_event_store", None)
        now = time.time()
        try:
            for sid in self._continuation_candidate_sessions(now):
                self._continuation_observed_at[sid] = now
                self._continuation_observed_ts[sid] = max(
                    self._continuation_observed_ts.get(sid, 0.0),
                    max(
                        (
                            float(it.get("terminal_at") or it.get("created_at") or 0)
                            for it in self._hq.snapshot_items()
                            if str(it.get("session_id") or "") == sid
                        ),
                        default=0.0,
                    ),
                )
                receipt = record_yield_continuation(
                    self._hq,
                    session_id=sid,
                    event_store=event_store,
                    now=now,
                    authorization_probe=self._coordinator_authorization_active,
                    mandate_probe=self._autonomy_mandate_probe(),
                )
                if receipt.get("waiting_id") and receipt.get("detail") in ("review", "job"):
                    from llm_loop.core.autonomy_mandate import AutonomyMandateStore

                    AutonomyMandateStore(self._audit_dir()).remember_wait(
                        receipt["waiting_id"], receipt["waiting_rev"], receipt["detail"]
                    )
                if receipt.get("recorded"):
                    logger.info(
                        "yield continuation recorded: sid=%s qid=%s handoff=%s",
                        sid[:8],
                        receipt.get("queue_id"),
                        receipt.get("handoff_id"),
                    )
            for row in promote_due_continuations(
                self._hq,
                event_store=event_store,
                now=now,
                authorization_probe=self._coordinator_authorization_active,
                mandate_probe=self._autonomy_mandate_probe(),
            ):
                if row.get("decision") == "admit" and row.get("applied"):
                    self.poke_session(str(row.get("session_id") or ""))
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环，下一 tick 重试
            logger.exception("yield continuation settlement held")

    def _settle_autonomy_crash_recovery(self, settings: Any) -> None:
        """自主授权会话在 run 中途重启（无 run.end、无在飞 run、无待派发项）→ 入队一次恢复轮次。"""

        from llm_loop.web.autonomy_recovery import settle_autonomy_crash_recovery

        audit_dir = self._audit_dir()
        try:
            rows = settle_autonomy_crash_recovery(
                self._hq, engine=self._engine, audit_dir=audit_dir
            )
        except Exception:  # noqa: BLE001 — 单次巡检失败不退出循环
            logger.exception("autonomy crash recovery held")
            return
        for row in rows:
            logger.info(
                "autonomy crash recovery: sid=%s generation=%s duplicate=%s",
                str(row.get("session_id") or "")[:8],
                str(row.get("generation") or "")[:12],
                row.get("duplicate"),
            )
            if not row.get("duplicate"):
                self.poke_session(str(row.get("session_id") or ""))

    def _reap_orphan_interjects(self, runner: Any) -> None:
        """interject_pending 孤儿回收：live run 已消失/换代的项回滚 queued.

        enqueue_interjection 接受后 run 若在轮边界消费 mailbox 前终止，该项
        会停在 interject_pending（此前仅进程重启 _load() 恢复）。判据与
        queue-interject 端点 CAS 同构：get_handle 为空或代次已换。runner 无
        get_handle 能力时保守跳过（退化为重启恢复现状）。
        """
        get_handle = getattr(runner, "get_handle", None)
        if not callable(get_handle):
            return

        def _alive(sid: str) -> str | None:
            try:
                handle = get_handle(sid)
                # handle 合同为 dict（runner.get_handle）；cast 收窄满足 pyright
                # （getattr 链产 object），形状不符在下方 Key/AttributeError 由
                # except 兜底视同探测失败。
                handle_map = cast(dict[str, Any], handle)
                if not handle_map:
                    return None
                return str(handle_map.get("run_generation") or "")
            except Exception:  # noqa: BLE001 - 探测失败视同无 live run
                return None

        requeued = self._hq.reap_orphan_interjects(_alive)
        if requeued:
            logger.info(
                "queue recovery reaped orphan interject(s): %d item(s)", len(requeued)
            )

    def _revoke_issued_continuation_claim(
        self, claimed: dict[str, Any], claim_id: str, reason: str
    ) -> None:
        """已签发但 run 未启动的凭据必须撤销（durable、跨重启有效），不得留悬空可复用凭据。"""

        if not claim_id:
            return
        from llm_loop.web.yield_continuation import revoke_continuation_claim_for_item

        try:
            receipt = revoke_continuation_claim_for_item(
                claimed, engine=self._engine, claim_id=claim_id, reason=reason
            )
            if not receipt.get("revoked"):
                logger.warning(
                    "continuation claim revoke not applied: qid=%s reason=%s",
                    claimed.get("queue_id"),
                    receipt.get("reason"),
                )
        except Exception:  # noqa: BLE001 — 撤销失败只记日志（凭据仍受 D 侧消费/过期门约束）
            logger.exception("continuation claim revoke failed: qid=%s", claimed.get("queue_id"))

    def _continuation_cancel_reason(self, sid: str) -> str:
        """取消事实探针（与 D 侧 attach 硬门同构）：读不到即 unknown（调用方拒绝派发）。"""

        try:
            from llm_loop.core.loop.engine import _background_cancel_reason

            return str(_background_cancel_reason(self._engine, sid) or "")
        except Exception:  # noqa: BLE001 — 取消事实不可读即未知
            return "unknown"

    def _continuation_live_budget(self) -> Any:
        """**当前**任务预算事实探针（D 侧权威解析；不可用即 unknown → 拒绝派发）。"""

        try:
            from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
                resolve_task_budget,
            )

            return resolve_task_budget()
        except Exception:  # noqa: BLE001 — 预算事实不可读即未知
            return {"status": "unknown", "reason": "task_budget_probe_failed"}

    def _due_sessions(self, now: float) -> list[tuple[str, dict[str, Any]]]:
        """每会话最老的 queued 项已达龄 → (sid, oldest) 列表（去重保序）."""
        seen: dict[str, dict[str, Any]] = {}
        for it in self._hq.snapshot_items():
            status = str(it.get("status") or "")
            sid = str(it.get("session_id") or "")
            if not sid:
                continue
            if status == "claimed":
                # 进程在领取后、run 启动前消失会留下 stale claim；会话若只剩它，
                # 没有任何路径会再触发 dispatch_claim 内的既有 reaper。此处把该会话
                # 纳入本轮目标：reaper 按机械 run 事实核验（not_started→回滚 queued，
                # active→不动），随后走同一原子领取路径，不新增任何重放语义。
                claimed_at = float(it.get("claimed_at") or 0)
                if claimed_at and now - claimed_at > _STALE_CLAIM_S:
                    seen.setdefault(sid, it)
                continue
            if status != "queued":
                continue
            created_at = float(it.get("created_at") or 0)
            if now - created_at < self._min_age_s:
                continue
            current = seen.get(sid)
            if current is None or created_at < float(current.get("created_at") or 0):
                seen[sid] = it
        return list(seen.items())

    def _execute_claimed(
        self,
        runner: Any,
        sid: str,
        claimed: dict[str, Any],
        expected_workspace_epoch: int | None = None,
    ) -> int:
        qid = str(claimed.get("queue_id") or "")
        message = str(claimed.get("message") or "")

        def _terminal(status: str, run_error: str | None) -> None:
            try:
                if status == "not_started":
                    self._hq.release(sid, qid)
                    self._record_start_failure(sid)
                else:
                    self._hq.mark_terminal(sid, qid, status, run_error)
            except Exception:  # noqa: BLE001 - 回写失败只记日志
                logger.exception(
                    "queue fallback terminal 回写失败: sid=%s qid=%s status=%s",
                    sid[:8], qid, status,
                )

        # P1-1：冻结 attachment_facts（含 realtime 视觉证据 evidence_refs）必须
        # 进入 run 输入（runner.start → run_stream user_metadata，与
        # /chat/stream 同构契约）；否则兜底派发的视觉 turn 会静默丢失证据。
        frozen_facts = list(claimed.get("attachment_facts") or [])
        user_metadata: dict[str, Any] | None = None
        if qid:
            user_metadata = {"human_turn_queue_id": qid}
            if frozen_facts:
                user_metadata["attachments"] = frozen_facts

        _issued_claim_id = ""
        # V12-B6（D8 §4.2）：过载旧账本条目永不经普通 runner.start 派发（那会刷新预算、
        # 绕过凭据验真、可能重放已结算回执）。即使被旧进程/旧账本领取，也在此硬拒绝并
        # 降级为只读观测；唯一可派发权威 = run.yield_handoff 接续项。
        if str(claimed.get("origin") or "") in _OVERLOAD_OBSERVATION_ORIGINS:
            logger.info(
                "overload observation dispatch refused: sid=%s qid=%s origin=%s",
                sid[:8],
                qid,
                claimed.get("origin"),
            )
            try:
                facts = claimed.get("handoff") if isinstance(claimed.get("handoff"), dict) else {}
                from llm_loop.web.human_turn_queue import (
                    OVERLOAD_HANDOFF_ORIGIN,
                    handoff_facts_sha256,
                )

                if facts and str(claimed.get("origin") or "") == OVERLOAD_HANDOFF_ORIGIN:
                    self._hq.mark_handoff_observation_only(
                        qid,
                        expected_facts_sha256=handoff_facts_sha256(facts),
                        reason_code="overload_handoff_observation_only",
                        now=time.time(),
                    )
                else:
                    self._hq.release(sid, qid)
            except Exception:  # noqa: BLE001 — 观测化失败只记日志，绝不启动 run
                logger.exception("overload observation demote failed: qid=%s", qid)
            return 0
        # V12-B5：接续项必须携带服务端签发的可核验凭据；未签发即不启动 run
        # （不重放原消息、不静默以普通新 run 刷新预算），条目降级回非活跃 pending。
        if str(claimed.get("origin") or "") == YIELD_CONTINUATION_ORIGIN:
            from llm_loop.web.yield_continuation import continuation_claim_for_item

            try:
                issued = continuation_claim_for_item(
                    claimed,
                    engine=self._engine,
                    cancel_probe=lambda: self._continuation_cancel_reason(sid),
                    live_budget_probe=self._continuation_live_budget,
                    expected_ingress_channel="web",
                    authorization_probe=self._coordinator_authorization_active,
                    mandate_probe=self._autonomy_mandate_probe(),
                )
            except Exception:  # noqa: BLE001 - R9 patch c37fa5ad6489 P1-2b:
                # 契约违规的 handoff facts 在 claim 内抛异常不得把条目永久卡在
                # claimed（reaper 只清超时 claim，刚领取的未超时）——降级
                # fail-closed，对齐下方 refused 分支语义。
                logger.exception("yield continuation claim contract violation: qid=%s", qid)
                try:
                    self._hq.demote_continuation(
                        qid,
                        reason_code="yield_continuation_claim_contract_violation",
                        now=time.time(),
                        final=False,
                    )
                except Exception:  # noqa: BLE001 — 降级失败只记日志
                    logger.exception("yield continuation demote failed: qid=%s", qid)
                return 0
            if not issued.get("ok"):
                reason_code = str(issued.get("reason_code") or "yield_continuation_claim_invalid")
                logger.info(
                    "yield continuation claim refused: sid=%s qid=%s reason=%s",
                    sid[:8],
                    qid,
                    reason_code,
                )
                try:
                    self._hq.demote_continuation(
                        qid,
                        reason_code=reason_code,
                        now=time.time(),
                        final=reason_code in _CONTINUATION_FINAL_REASONS,
                    )
                except Exception:  # noqa: BLE001 — 降级失败只记日志，条目保持 claimed 由 reaper 处置
                    logger.exception("yield continuation demote failed: qid=%s", qid)
                return 0
            user_metadata = dict(user_metadata or {})
            user_metadata["yield_continuation_claim"] = issued["claim"]
            _issued_claim_id = str(issued["claim"].get("claim_id") or "")
            # V12-B6：凭据必须锚定到账本（否则无法在取消/HOLD/终态路径撤销）。锚定失败
            # → 立即撤销凭据、绝不启动 run（fail-closed：不留无法追踪的活凭据）。
            try:
                anchored = self._hq.record_continuation_claim(
                    qid, claim_id=_issued_claim_id, now=time.time()
                )
            except Exception:  # noqa: BLE001 — 锚定异常按未锚定处理
                anchored = {"applied": False, "reason_code": "anchor_exception"}
            if not anchored.get("applied"):
                logger.warning(
                    "continuation claim anchor failed: sid=%s qid=%s reason=%s",
                    sid[:8],
                    qid,
                    anchored.get("reason_code"),
                )
                self._revoke_issued_continuation_claim(
                    claimed, _issued_claim_id, "claim_anchor_failed"
                )
                try:
                    self._hq.demote_continuation(
                        qid,
                        reason_code="yield_continuation_claim_anchor_failed",
                        now=time.time(),
                        final=False,
                    )
                except Exception:  # noqa: BLE001 — 降级失败只记日志
                    logger.exception("yield continuation demote failed: qid=%s", qid)
                return 0

        try:
            from llm_loop.core.trace_leak.ingress_token import delegate_ingress, issue_ingress
            from llm_loop.web.human_turn_queue import COORDINATION_ORIGIN

            ingress = issue_ingress("web")
            if claimed.get("origin") == COORDINATION_ORIGIN and not str(claimed.get("origin_operation_id") or "").endswith("-0"):
                ingress = delegate_ingress(ingress, entry="coordination_followup")

            # expected_workspace_epoch（M0 绑定）：None 时 runner 既有守卫缺省
            # 跳过（测试注入/无代次概念的引擎不受影响）。
            from llm_loop.web.human_turn_queue import coordinator_claim_callback

            claim_callback = coordinator_claim_callback(self._hq, claimed)
            handle, _q = runner.start(
                sid,
                message,
                model=claimed.get("model"),
                reasoning_effort=claimed.get("reasoning_effort"),
                reasoning_mode=str(claimed.get("reasoning_mode") or "auto"),
                ingress=ingress,
                terminal_callback=_terminal,
                **({"before_start": claim_callback} if claim_callback is not None else {}),
                user_metadata=user_metadata,
                expected_workspace_epoch=expected_workspace_epoch,
            )
        except WorkspaceChangedError:
            self._revoke_issued_continuation_claim(claimed, _issued_claim_id, "workspace_changed")
            # 工作区切换竞态：环境级回滚，不计入目标失败退避（A05 语义分离）
            logger.info(
                "queue fallback workspace changed, requeued: sid=%s qid=%s",
                sid[:8],
                qid,
            )
            self._hq.release(sid, qid)
            return 0
        except WorkspaceAdmissionBusyError:
            self._revoke_issued_continuation_claim(
                claimed, _issued_claim_id, "workspace_admission_busy"
            )
            # 工作区准入排队超时：环境级回滚，不计入目标失败退避（A05 语义分离）
            logger.info(
                "queue fallback workspace admission busy, requeued: sid=%s qid=%s",
                sid[:8],
                qid,
            )
            self._hq.release(sid, qid)
            return 0
        except Exception:  # noqa: BLE001 - 启动异常回滚保持 FIFO
            self._revoke_issued_continuation_claim(claimed, _issued_claim_id, "start_failed")
            logger.exception("queue fallback start failed: sid=%s qid=%s", sid[:8], qid)
            self._hq.release(sid, qid)
            self._record_start_failure(sid)
            return 0
        if handle is None:
            self._revoke_issued_continuation_claim(claimed, _issued_claim_id, "run_not_started")
            # 二审 P2-2（SA-REVIEW-FIX-20261125）：session_busy 竞态与不明失败
            # 分离——start 前置 liveness probe 已挡住常态 busy；此处 handle=None
            # 若复核仍明确 busy（probe 后竞态窗口），属竞态不是目标故障：不计入
            # A05 失败退避（否则该目标自身 run 终态唤醒会在退避窗口被 defer
            # 吞掉，60s→600s 内条目滞留），条目回滚留队等终态事件/tick 兜底。
            # probe 异常或复核不 busy=不明失败：保留既有退避语义（fail-closed）。
            self._hq.release(sid, qid)
            try:
                busy_now = bool(runner.is_running(sid)) or bool(
                    runner.is_sync_active(sid)
                )
            except Exception:  # noqa: BLE001 - 复核不了按不明失败处理
                busy_now = False
            if not busy_now:
                self._record_start_failure(sid)
            else:
                logger.info(
                    "queue fallback session_busy race, requeued without backoff: "
                    "sid=%s qid=%s",
                    sid[:8],
                    qid,
                )
            return 0
        # 派发成功：解除该目标的失败退避（A05 隔离随成功收敛）
        self._fail_streak.pop(sid, None)
        self._defer_until.pop(sid, None)
        logger.info(
            "queue server-fallback dispatched: sid=%s qid=%s", sid[:8], qid
        )
        return 1
