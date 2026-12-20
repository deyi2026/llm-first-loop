"""Human Turn Queue：生成中排队的 Human Turn 的后端 durable 事实源.

设计契约（feature/webui-human-turn-queue-20260910）：
- 队列是后端 durable 事实：JSON 落盘，刷新/切会话/多标签/进程重启不丢不串。
- 入队时冻结本条事实：session_id / message / attachment refs+facts / model /
  reasoning_effort / created_at / queue_id——后续派发只消费冻结值，不读前端内存。
- 状态机：queued → claimed（dispatch 原子领取）→ completed | failed；
  queued → cancelled（用户取消）。
- FIFO：按 created_at 升序派发，同毫秒按入队序号 tie-break。
- claimed reaper：CLAIM_TIMEOUT_S 只表示“需要核验”，不是 run 死亡证明。超时后先
  读取机械 run/事件事实：active 保持 claimed；未开始才回滚 queued；已落 human ingress
  但无 run.end 进入 recovery_required（禁止整轮自动重发）；已有 run.end 则收敛终态。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar

try:
    import fcntl  # noqa: F401 — POSIX 跨进程写互斥（Windows 等平台退化为实例内锁）
except ImportError:  # pragma: no cover
    fcntl = None

logger = logging.getLogger(__name__)

QUEUE_FILENAME = "human_turn_queue.json"
QUEUE_VERSION = 1
# claimed 悬挂回滚阈值：前端领取后应在数秒内发起正式 chat 请求；
# 60s 覆盖慢网络与短暂卡顿，同时避免崩溃标签长时间阻塞队列。
CLAIM_TIMEOUT_S = 60.0
INTERJECT_RECEIPT_VISIBLE_S = 8.0
# 终态滚动历史上限（compact 保最近 N 条终态）。可观测性 M1b：全局聚合视图的
# 数据窗口即此值——端点以 window_terminal_cap 如实标注（B5：防误读全历史）。
TERMINAL_HISTORY_KEEP_N = 500
COORDINATION_ORIGIN = "task_center_coordination"
TASK_CENTER_PLAN_ORIGIN = "task_center_plan"
TASK_CENTER_FOLLOWUP_ORIGIN = "task_center_plan_followup"
ESCALATION_RESUME_ORIGIN = "escalation_resume"
COORDINATION_MAX_FOLLOWUPS = 3
COORDINATION_FOLLOWUP_S = 120.0
COORDINATION_INSPECT_S = 60.0
COORDINATION_WAIT_INSPECT_S = 600.0

# ── V12-P0-529-B：过载耗尽可恢复交接（账本侧机械常量与摘要；判据/策略在
# overload_handoff.py，本文件不 import 它以免循环依赖）──
OVERLOAD_HANDOFF_ORIGIN = "overload_handoff"
# 非活跃态：不进 _active_items_locked（不占 FIFO、不阻塞人类轮次）、不可被领取。
HANDOFF_PENDING_STATUS = "handoff_pending"
HANDOFF_ADMISSION_TTL_S = 300.0
HANDOFF_MAX_START_ATTEMPTS = 3
HANDOFF_DEMOTE_RECHECK_S = 60.0
RC_HANDOFF_RECORDED = "overload_handoff_recorded"
RC_HANDOFF_DUPLICATE = "overload_handoff_duplicate"
RC_HANDOFF_NO_BINDING = "overload_handoff_no_queue_binding"
RC_HANDOFF_ITEM_NOT_CLAIMED = "overload_handoff_item_not_claimed"
RC_HANDOFF_GENERATION_MISMATCH = "overload_handoff_generation_mismatch"
RC_HANDOFF_ORIGINAL_CHANGED = "overload_handoff_original_changed"
RC_HANDOFF_FACTS_INVALID = "overload_handoff_facts_invalid"
RC_HANDOFF_STATE_CHANGED = "overload_handoff_state_changed"
RC_HANDOFF_FACTS_CHANGED = "overload_handoff_facts_changed"
RC_HANDOFF_DECISION_INVALID = "overload_handoff_decision_invalid"
RC_HANDOFF_MISSING = "overload_handoff_missing"
RC_HANDOFF_PERSIST_UNCERTAIN = "overload_handoff_persist_uncertain"
RC_HANDOFF_NOT_COMMITTED = "overload_handoff_not_committed"
HOLD_FACTS_INVALID = "overload_handoff_facts_invalid_hold"
HOLD_ADMISSION_STALE = "overload_handoff_admission_stale"
HOLD_START_ATTEMPTS_EXHAUSTED = "overload_handoff_start_attempts_exhausted"

# ── V12-P0-529-B3：普通直接发送（无 queue_id）的事故入口观察项 ──
# 观察项是非活跃态：不进 _active_items_locked（不占 FIFO、不阻塞人类轮次）、
# 任何领取方都不可领；**不存原消息**（防重放）、**不伪造 claim**（无 claimed_at /
# claimed_by / accepted_run_generation）。只存服务端可信事实：会话、baseline_seq
# （入队时刻事件流 max_seq）、工作区与入队时模型；身份键为服务端生成的 ingress_id，
# 客户端 submission_id 一律不作为身份或授权依据。
OVERLOAD_DIRECT_ORIGIN = "overload_direct_observation"
DIRECT_OBSERVED_STATUS = "direct_observed"
RC_DIRECT_OBSERVED = "overload_direct_observed"
RC_DIRECT_DUPLICATE = "overload_direct_duplicate"
RC_DIRECT_ESTABLISHED = "overload_direct_handoff_established"
RC_DIRECT_OBSERVATION_MISSING = "overload_direct_observation_missing"
RC_DIRECT_OBSERVATION_CHANGED = "overload_direct_observation_changed"
RC_DIRECT_OBSERVATION_STATE = "overload_direct_observation_state"
RC_DIRECT_EXPIRED = "overload_direct_observation_expired"
RC_DIRECT_FACTS_INVALID = "overload_direct_facts_invalid"
RC_DIRECT_PERSIST_UNCERTAIN = "overload_direct_persist_uncertain"
RC_DIRECT_NOT_COMMITTED = "overload_direct_not_committed"

# ── V12-B5：安全让出 / 已结算截断的统一接续项（非活跃；仅 server-fallback 可领）──
# 判据、权威事实核验与凭据签发在 yield_continuation.py；本文件只提供账本机械面
# （唯一性幂等、CAS 提升、领取闸复用既有 handoff 闸），不新建第二账本。
YIELD_CONTINUATION_ORIGIN = "yield_continuation"
RC_CONTINUATION_RECORDED = "yield_continuation_recorded"
RC_CONTINUATION_DUPLICATE = "yield_continuation_duplicate"
RC_CONTINUATION_FACTS_INVALID = "yield_continuation_facts_invalid"
RC_CONTINUATION_DECISION_INVALID = "yield_continuation_decision_invalid"
RC_CONTINUATION_STATE_CHANGED = "yield_continuation_state_changed"
RC_CONTINUATION_FACTS_CHANGED = "yield_continuation_facts_changed"
RC_CONTINUATION_MISSING = "yield_continuation_missing"
RC_CONTINUATION_PERSIST_UNCERTAIN = "yield_continuation_persist_uncertain"
RC_CONTINUATION_NOT_COMMITTED = "yield_continuation_not_committed"
RC_CONTINUATION_CLAIM_STATE_CHANGED = "yield_continuation_claim_state_changed"
RC_CONTINUATION_CLAIM_INVALID = "yield_continuation_claim_invalid"
RC_CONTINUATION_DISPATCHABLE_CONFLICT = "yield_continuation_dispatchable_conflict"
RC_CONTINUATION_RECHECK_REQUESTED = "yield_continuation_recheck_requested"
RC_CONTINUATION_RECHECK_NOT_ELIGIBLE = "yield_continuation_recheck_not_eligible"
# ── V13-D2：人工授权「已承接结清」（终态 HOLD 的唯一正规终态出口）──
RC_CONTINUATION_ABSORB_NOT_ELIGIBLE = "yield_continuation_absorb_not_eligible"
RC_CONTINUATION_ABSORB_UNSETTLED = "yield_continuation_absorb_unsettled"
RC_CONTINUATION_ABSORB_GOAL_MISMATCH = "yield_continuation_absorb_goal_mismatch"
RC_CONTINUATION_ABSORB_INVALID = "yield_continuation_absorb_invalid"

# ── Owner 2026-12-12 03:08 指令（TASK-e45cd68b-008）：审批接续通知的「已生效」机械终态 ──
# 背景（Owner 03:07 实测）：9 条 escalation_resume 的底数工作（verify 回执批准 + lane
# 合并入 main）早已完成，但通知停在 queued——队首被长 Run claimed 阻塞时 server-fallback
# 无法领取（FIFO 不越过队首），旧机制只能等队首让位后逐条模型消费。本组常量支撑受管
# 「已生效」终态：机械判据在 escalation.verify_receipt_served_fact（request approved +
# receipt scope=merge PASS + lane head 可达 main），本文件只做账本内 CAS 写入。
# 语义与 absorbed 同构：fail-closed 零写入、幂等、persist 不确定如实回执、审计全保留、
# 不重放、不消费一次性令牌、不删除未执行审批。
ESCALATION_RESUME_SERVED_STATUS = "served"
RC_ESCALATION_SERVED_NOT_ELIGIBLE = "escalation_resume_served_not_eligible"
RC_ESCALATION_SERVED_MISSING = "escalation_resume_served_missing"
RC_ESCALATION_SERVED_IDENTITY = "escalation_resume_served_identity_changed"
RC_ESCALATION_SERVED_PERSIST_UNCERTAIN = "escalation_resume_served_persist_uncertain"
RC_ESCALATION_SERVED_NOT_COMMITTED = "escalation_resume_served_not_committed"

# ── V12-B6：过载旧账本条目只作观测/绑定（可派发权威唯一 = run.yield_handoff 接续项）──
# 观测标记写入后条目永不可领取、不可提升；已 queued/claimed 的旧条目被降级回非活跃。
RC_HANDOFF_OBSERVATION_ONLY = "overload_handoff_observation_only"
RC_HANDOFF_OBSERVATION_STATE_CHANGED = "overload_handoff_observation_state_changed"
RC_HANDOFF_OBSERVATION_MISSING = "overload_handoff_observation_missing"
RC_HANDOFF_OBSERVATION_PERSIST_UNCERTAIN = "overload_handoff_observation_persist_uncertain"
RC_HANDOFF_OBSERVATION_NOT_COMMITTED = "overload_handoff_observation_not_committed"

_DIRECT_BINDING_FIELDS = (
    "queue_id",
    "session_id",
    "status",
    "origin",
    "origin_operation_id",
    "workspace_scope",
    "workspace_epoch",
    "baseline_seq",
    "model",
)

_HANDOFF_BINDING_FIELDS = (
    "queue_id",
    "session_id",
    "status",
    "origin",
    "origin_operation_id",
    "workspace_scope",
    "workspace_epoch",
    "claimed_at",
    "claimed_by",
    "accepted_run_generation",
    "message",
)


def _safe_reason_token(reason: Any) -> bool:
    text = str(reason or "")
    return bool(text) and text.isascii() and text.replace("_", "").isalnum() and len(text) <= 64


def handoff_binding_sha256(item: dict[str, Any]) -> str:
    """原条目绑定摘要：记录面 pre-read 与锁内权威态的一致性判据（防 TOCTOU）。"""
    subset = {k: item.get(k) for k in _HANDOFF_BINDING_FIELDS}
    handoff = item.get("handoff")
    subset["handoff_id"] = handoff.get("handoff_id") if isinstance(handoff, dict) else None
    raw = json.dumps(subset, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def handoff_facts_sha256(facts: dict[str, Any]) -> str:
    """交接事实摘要：到期提升的 CAS 判据（判据所依据的事实必须仍是账本里的事实）。"""
    raw = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def direct_observation_sha256(item: dict[str, Any]) -> str:
    """直接发送观察项绑定摘要：建立/过期面的 TOCTOU 判据（防 pre-read 与锁内漂移）。"""
    subset = {k: item.get(k) for k in _DIRECT_BINDING_FIELDS}
    blob = json.dumps(subset, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _now() -> float:
    return time.time()


class QueuePersistError(RuntimeError):
    """持久化失败分级（Phase3 D2 二分，对齐 schedule 的同名取舍）.

    stage:
      - ``definitely_not_committed``：临时文件写入失败，目标文件必然未变；
      - ``commit_outcome_uncertain``：rename 失败，内存态与磁盘态无法裁决。
    调用方（Web 端点）必须以 503 + 错误码如实透出，不得静默吞掉或假装成功。
    """

    def __init__(self, stage: str, detail: str = "") -> None:
        super().__init__(f"human turn queue persist {stage}: {detail}")
        self.stage = stage


class ApprovalInterjectError(RuntimeError):
    """A click is only a request to deliver an already authorized notice."""

    def __init__(self, reason: str, unavailable: bool = False) -> None:
        self.reason = reason
        self.unavailable = unavailable
        super().__init__(reason)


def _escalation_resume_claim_gate(audit_dir: str, head: dict) -> tuple[str, bool]:
    """escalation_resume 条目 claim 前再校验（token 有效性 + 来源 Goal 归属）。

    返回 ``(reason, unavailable)``：
    - ``reason == ""`` → 准入通过；
    - ``unavailable=True`` → 账本缺失/损坏/暂不可读：调用方必须 HOLD（不执行、不取消）；
    - ``unavailable=False`` → 已证明无效（过期/撤销/身份不一致）：调用方按既有语义落终态。

    「读不到」与「已证明不一致」必须分开：前者是可恢复的等待，后者才是拒绝。
    绑定单一权威源（merge review P2）：入队侧（resume_enqueue_once）与 claim
    侧都只认 managed_wait.goal_id 这一登记簿——origin_goal_id 只是创建时的
    来源快照，可能与等待登记分化；两闸用同一字段才不会「按 A 登记入队、
    按 B 校验领取」。
    """
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.tools.escalation import EscalationStore, approval_resume_active

    rid = str(head.get("origin_operation_id") or "")
    ledger_path = Path(audit_dir) / "escalation_requests.json"
    store = EscalationStore(str(ledger_path))
    try:
        rec = store.get(rid)
    except Exception as exc:  # noqa: BLE001 — 账本损坏/暂不可读按 HOLD 处理
        logger.warning("escalation ledger unreadable (rid=%s): %s", rid, exc)
        return "escalation_resume_ledger_unavailable", True
    if rec is None:
        if not ledger_path.exists():
            # 账本整体缺失：无法证明该 request 已失效 → 不可取消。
            return "escalation_resume_ledger_unavailable", True
        return "escalation_resume_expired_or_unbound", False
    try:
        still_active = approval_resume_active(rec, audit_dir=audit_dir)
    except Exception as exc:  # noqa: BLE001 — 审批资格暂不可读按 HOLD 处理
        logger.warning("approval resume state unreadable (rid=%s): %s", rid, exc)
        return "escalation_resume_approval_unavailable", True
    if not still_active:
        return "escalation_resume_expired_or_unbound", False
    wait = rec.get("managed_wait") or {}
    bound_goal = str(wait.get("goal_id") or "")
    if not bound_goal:
        return "escalation_resume_expired_or_unbound", False
    sid = str(head.get("session_id") or "")
    scope = str(head.get("workspace_scope") or "")
    if (rec.get("session_id") != sid or not scope
            or not HumanTurnQueue.same_workspace_scope(scope, str(wait.get("workspace") or ""))):
        return "escalation_resume_scope_changed", False
    goals_path = Path(audit_dir) / "goals.jsonl"
    goals = GoalStore(audit_dir)
    try:
        identity = goals.active_identity(sid)
    except Exception as exc:  # noqa: BLE001 — GoalStoreCorruptionError 等按 HOLD 处理
        logger.warning("goal ledger unreadable (sid=%s): %s", sid[:8], exc)
        return "escalation_resume_goal_ledger_unavailable", True
    if identity is None:
        if not goals_path.exists():
            # 账本整体缺失：无法证明 owner 已变更 → 不可取消。
            return "escalation_resume_goal_ledger_unavailable", True
        return "escalation_resume_owner_changed", False
    if identity != (bound_goal, str(wait.get("generation") or "")):
        return "escalation_resume_owner_changed", False
    return "", False


class HumanTurnQueue:
    """会话级 human turn 队列（JSON 文件持久化为 durable 事实）.

    并发契约：读方法在实例内 _lock 下近似一致；写方法（enqueue/dispatch/
    release/cancel/interject 域/终态/compact）经 _exclusive_locked 全局互斥
    ——实例内 threading 锁 + 跨进程 flock + 锁内以磁盘 fresh reload 为起点，
    共享 data_dir 的多进程写互斥且单赢家（fcntl 不可用平台如实退化为实例
    内锁）。落盘为原子写（tempfile + os.replace）。
    """

    def __init__(
        self,
        data_dir: str | Path,
        claim_timeout_s: float = CLAIM_TIMEOUT_S,
        claim_state_probe: Callable[[str, str], str] | None = None,
        workspace_scope: str | None = None,
        legacy_scope_resolver: Callable[[str], str | None] | None = None,
        scope_provider: Callable[[], tuple[str | None, int | None]] | None = None,
    ) -> None:
        self._path = Path(data_dir) / QUEUE_FILENAME
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []
        self._operation_receipts: dict[str, dict[str, Any]] = {}
        self._load_unconfirmed = False
        self._seq = 0
        self._claim_timeout_s = claim_timeout_s
        self._claim_state_probe = claim_state_probe
        # M0 workspace/epoch 绑定（SA-RESUME-20261125）：本进程归属工作区根
        # （与 engine.workspace_root 同源）。非空时 enqueue 给条目盖章
        # workspace_scope，dispatch_claim 按 expected_workspace_scope 过滤——
        # 共享 data_dir 的多进程互不派发对方工作区的条目。升级前存量条目无
        # 盖章，仅在 legacy_scope_resolver（装配方经 SessionStore 既有
        # identity owner 机制组装）机械证明归属本工作区时可领取；未知/歧义/
        # 他区一律 HOLD 留队（fail-closed，不自动分配）。缺省 None=遗留行为
        # 不变（不盖章、不过滤、不解析）。
        self._workspace_scope = str(workspace_scope) if workspace_scope else None
        self._legacy_scope_resolver = legacy_scope_resolver
        # SA-SCOPE-HOTFIX-20261125（实机 q_c8a77451fdfb/q_a26bb24ce757 错章
        # EVO worktree 缺陷根治）：队列单例按 data_dir 缓存可跨 workspace 切换
        # 长寿命——构造时冻结 scope 在切换后成为"历史工作区"导致错章/错滤。
        # scope_provider 每次盖章实时读引擎当前 (workspace_root, epoch)，单例
        # 不再冻结动态 workspace；provider 异常 fail-closed（返回无章 → 领取
        # 侧按 legacy/无章路径裁决）。缺省退化为构造时冻结值（遗留兼容）。
        self._scope_provider = scope_provider

        # 进程启动期一次性重启恢复（live handoff 死亡 → durable queued 意图）；
        # 运行期 fresh reload 不做此重排（见 _recover_process_restart）。
        # P1-1（full_test 审查 subagent_48c95c6191a6）：构造期 load+恢复写
        # 同样纳入全局互斥——多进程构造竞态下无锁 _save 会以 stale 视图覆盖
        # 他进程刚写入的条目/领取事实。_exclusive_locked = flock + fresh
        # reload，恢复写全局单赢家（恢复语义不变：活性证明通过则保留 pending）。
        with self._exclusive_locked():
            self._recover_process_restart()

    def current_workspace_scope(self) -> str | None:
        """当前可信 workspace_scope（公开薄封装，供 origin 过滤查询对齐派工盖章）。"""
        return self._current_scope_epoch()[0]

    def _current_scope_epoch(self) -> tuple[str | None, int | None]:
        """当前可信 (workspace_scope, epoch)：优先 scope_provider 实时读取，
        调用方应在 engine.workspace_snapshot 内调用保证原子一致；provider
        异常 → (None, None)（fail-closed：不盖章，交由领取侧裁决）；无
        provider → 构造时冻结值（遗留行为不变）。"""
        if self._scope_provider is not None:
            try:
                scope, epoch = self._scope_provider()
                return (
                    str(scope) if scope else None,
                    int(epoch) if epoch is not None else None,
                )
            except Exception:  # noqa: BLE001 — 读取失败不虚构归属
                logger.exception("queue scope_provider failed; treat as unbound")
                return (None, None)
        return (self._workspace_scope, None)

    # ------------------------------------------------------------------ 持久化

    def _load(self) -> None:
        """纯磁盘投影（fresh reload 路径）：JSON→内存，无任何语义迁移.

        interject_pending 是进程本地 live-run handoff——fresh reload 若顺带
        重排会把 live handoff 破坏成 queued（重复派发）。重启/孤儿恢复独立：
        重启走 _recover_process_restart（仅构造期一次性）；孤儿走既有
        reap_orphan_interjects 活性证明路径。"""
        self._load_unconfirmed = False
        self._operation_receipts = {}
        self._coordination_cases: dict[str, dict[str, Any]] = {}
        if not self._path.exists():
            self._items = []
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            items = raw.get("items", [])
            assert isinstance(items, list)
            receipts = raw.get("operation_receipts", {})
            assert isinstance(receipts, dict) and all(isinstance(v, dict) for v in receipts.values())
            cases = raw.get("coordination_cases", {})
            assert isinstance(cases, dict) and all(isinstance(v, dict) for v in cases.values())
            self._operation_receipts = receipts
            self._coordination_cases = cases
        except Exception:  # noqa: BLE001 — 损坏文件如实降级为空队列并告警（不中断服务）
            logger.exception("human turn queue 文件损坏，按空队列处理: %s", self._path)
            self._load_unconfirmed = True
            items = []
        self._items = [it for it in items if isinstance(it, dict)]
        self._seq = max((int(it.get("_seq", 0)) for it in self._items), default=0)

    def _recover_process_restart(self) -> None:
        """进程启动期一次性重启恢复（构造时调用；持调用方锁）.

        interject_pending is a process-local live-run handoff. 恢复前经既有
        claim_state_probe（runner 活性 + 跨进程 lease 的机械事实）做活性/归属
        证明：证明 run 仍 active → 保留 live handoff（同进程多实例构造或
        接管窗口，绝不因刷新重排）；无法证明（not_started/unknown/未注入）
        → 信箱不可达，恢复 durable queued 意图。运行期 fresh reload 绝不
        调用此方法；孤儿回收另有 reap_orphan_interjects 活性证明路径。
        """
        recovered_pending = False
        for it in self._items:
            if it.get("status") != "interject_pending":
                continue
            if self._probe_claim_state(
                str(it.get("session_id")), str(it.get("queue_id"))
            ) == "active":
                continue  # 活性证明通过：run 仍在，保留 pending 不重排
            it["status"] = "queued"
            it["requeued_at"] = _now()
            it["requeued_from"] = "interject_process_restart"
            recovered_pending = True
        if recovered_pending:
            self._save()

    def _save(self) -> None:
        payload = {"version": QUEUE_VERSION, "items": self._items, "operation_receipts": self._operation_receipts, "coordination_cases": self._coordination_cases}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=QUEUE_FILENAME, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
        except BaseException as exc:
            if tmp:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            # D2 二分（Phase3 §4.4，对齐 schedule 持久化分级）：临时文件创建/写入
            # 失败 ⇒ 目标文件必然未变 ⇒ definitely_not_committed；磁盘上无半写状态。
            raise QueuePersistError("definitely_not_committed", str(exc)) from exc
        try:
            os.replace(tmp, self._path)
        except BaseException as exc:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            # D2 二分：rename 失败时内存态已更新而磁盘旧文件可能已被替换或未替换，
            # 调用方不得假设任何一侧 ⇒ commit_outcome_uncertain（如实标注，不假装闭环）。
            raise QueuePersistError("commit_outcome_uncertain", str(exc)) from exc

    # ------------------------------------------------------------------ 内部

    @contextmanager
    def _exclusive_locked(self) -> Iterator[None]:
        """写侧全局互斥：实例内 threading 锁 + 跨进程 flock + 锁内 fresh reload.

        持久化是全文件覆盖写（tempfile+os.replace），实例内存是全量权威——
        共享 data_dir 的多进程（如多 workspace web 进程）若各自持 stale 内存
        视图互相覆盖，会丢他实例刚写入的条目/领取事实；仅靠实例内锁或原子
        replace 都不构成全局单赢家。写路径统一契约：flock 互斥 → 以磁盘
        fresh reload 为起点 → 读改写 → 原子替换落盘。锁文件与队列文件同
        目录（``human_turn_queue.json.lock``）。fcntl 不可用平台退化为实例
        内锁（契约如实降级，不虚称跨进程安全；8903 单进程部署不受影响）。
        """
        with self._lock:
            # 锁文件先于队列文件创建：新 data_dir 下 os.open 直接 ENOENT，
            # 故先确保目录存在（_save 自带 mkdir，但锁打开在 _save 之前）。
            self._path.parent.mkdir(parents=True, exist_ok=True)
            lock_fd = os.open(
                str(self._path.parent / (QUEUE_FILENAME + ".lock")),
                os.O_CREAT | os.O_RDWR,
                0o600,
            )
            try:
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX)
                self._load()  # fresh reload：磁盘为权威起点，防 stale 视图覆盖
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)

    def _probe_claim_state(self, session_id: str, queue_id: str) -> str:
        """Return one closed mechanical claim state; uncertainty fails closed."""
        probe = self._claim_state_probe
        if probe is None:
            return "unknown"
        try:
            state = str(probe(session_id, queue_id) or "unknown")
        except Exception:  # noqa: BLE001 - unknown must never become permission to replay
            logger.warning(
                "human turn claim state probe failed; keep claimed: sid=%s qid=%s",
                session_id,
                queue_id,
                exc_info=True,
            )
            return "unknown"
        if state not in {"not_started", "active", "ingress_open", "completed", "failed", "unknown"}:
            logger.warning("unknown human turn claim state %r; keep claimed", state)
            return "unknown"
        return state

    @staticmethod
    def _clear_recovery_fields(it: dict[str, Any]) -> None:
        it.pop("recovery_state", None)
        it.pop("recovery_required", None)

    def _reap_stale_claims_locked(self, now: float) -> None:
        """Reconcile stale claims from mechanical run facts; timeout alone never replays."""
        changed = False
        for it in self._items:
            if it.get("status") != "claimed":
                continue
            claimed_at = float(it.get("claimed_at") or 0)
            if not claimed_at or now - claimed_at <= self._claim_timeout_s:
                continue
            sid = str(it.get("session_id") or "")
            qid = str(it.get("queue_id") or "")
            state = self._probe_claim_state(sid, qid)
            if state == "not_started":
                it["status"] = "queued"
                it.pop("claimed_at", None)
                it.pop("claimed_by", None)
                self._clear_recovery_fields(it)
                it["requeued_at"] = now
                changed = True
            elif state in {"completed", "failed"}:
                it["status"] = state
                it["terminal_at"] = now
                it["reconciled_at"] = now
                it["reconciled_from"] = "durable_run_end"
                self._clear_recovery_fields(it)
                changed = True
            else:
                recovery_required = state == "ingress_open"
                if (
                    it.get("recovery_state") != state
                    or bool(it.get("recovery_required")) != recovery_required
                ):
                    it["recovery_state"] = state
                    it["recovery_required"] = recovery_required
                    changed = True
        if changed:
            self._save()

    def settle_crashed_claims(self, session_id: str, *, now: float | None = None) -> int:
        """把已证明「run 在终态前崩溃」的 stale claimed 项落终态（不重放任何内容）。

        仅由自主授权的 crash recovery 在**同时**证明（正式 run lease 空闲 + 最近一代
        无 run.end）后调用：此时 claimed 项既不会被原进程结算，也不再有在飞 run。
        落 failed 终态只为让 FIFO 队首不再被永久占用；不启动 run、不重发原消息。
        """

        ts = float(now if now is not None else _now())
        with self._exclusive_locked():
            changed = 0
            for it in self._items:
                if it.get("session_id") != session_id or it.get("status") != "claimed":
                    continue
                it["status"] = "failed"
                it["terminal_at"] = ts
                it["reconciled_at"] = ts
                it["reconciled_from"] = "autonomy_crash_recovery"
                it["run_error"] = "run_incomplete:run_crashed_before_terminal"
                self._clear_recovery_fields(it)
                changed += 1
            if changed:
                self._save()
            return changed

    def _active_items_locked(self, session_id: str) -> list[dict[str, Any]]:
        now = _now()
        out: list[dict[str, Any]] = []
        for it in self._items:
            if it.get("session_id") != session_id:
                continue
            status = it.get("status")
            if status in ("queued", "claimed", "interject_pending"):
                out.append(it)
                continue
            if status == "interject_received":
                received_at = float(it.get("received_at") or 0)
                if received_at and now - received_at <= INTERJECT_RECEIPT_VISIBLE_S:
                    out.append(it)
        return out

    @staticmethod
    def _public(it: dict[str, Any]) -> dict[str, Any]:
        """对外视图：剥离内部 _seq；附 Phase3 G1 分级回执派生字段.

        grade 优先级（机械判据，不做语义判断）：
        denied > requeued > applied > continued_before_final > received >
        accepted(=interject_pending 受理≠生效) > queued > cancelled/completed/failed。
        """
        view = {k: v for k, v in it.items() if not k.startswith("_")}
        # V13 阶段2（lane-d3b05e2e）：幂等键显式提升到顶层——前端不再挖掘
        # ``handoff`` facts 深层；缺失（理论上不该发生，record_continuation 已强制）
        # 时为空串，前端据空值禁用 reapply/settle 按钮而非发出必 409 的请求。
        raw_handoff = it.get("handoff")
        _handoff_facts = raw_handoff if isinstance(raw_handoff, dict) else {}
        view["handoff_id"] = str(_handoff_facts.get("handoff_id") or "")
        status = str(view.get("status") or "")
        if status == "interject_denied":
            grade, reason = "denied", str(view.get("deny_reason") or "")
        elif status == "queued" and view.get("requeued_from"):
            grade, reason = "requeued", str(view.get("requeued_from"))
        elif view.get("applied_at"):
            grade, reason = "applied", str(view.get("applied_detail") or "")
        elif view.get("cbf_at"):
            grade, reason = "continued_before_final", str(view.get("cbf_detail") or "")
        elif status == "interject_received":
            grade, reason = "received", ""
        elif status == "interject_pending":
            grade, reason = "accepted", "受理≠生效：已进入 live run 信箱，等待轮边界"
        else:
            grade, reason = status or "unknown", ""
        view["grade"] = grade
        view["grade_reason"] = reason
        return view

    # ------------------------------------------------------------------ 公开 API

    def enqueue(
        self,
        session_id: str,
        message: str,
        attachments: list[dict[str, Any]] | None = None,
        model: str | None = None,
        model_change: bool = False,
        reasoning_effort: str | None = None,
        reasoning_mode: str = "auto",
        attachment_facts: list[dict[str, Any]] | None = None,
        origin: str = "",
        origin_operation_id: str = "",
    ) -> dict[str, Any]:
        """入队：冻结本条事实并落盘；返回完整条目（含 queue_id）.

        origin/origin_operation_id（SPEC-20260923-queue-recovery）：机械来源
        标记（如 barrier_window + 屏障操作号），供恢复重排等下游按事实筛选；
        缺省为空，旧语义不变。
        """
        now = _now()
        with self._exclusive_locked():
            return self._enqueue_locked(session_id, message, attachments, model,
                                        model_change, reasoning_effort, reasoning_mode,
                                        attachment_facts, origin, origin_operation_id, now)

    def _enqueue_locked(
        self,
        session_id: str,
        message: str,
        attachments: list[dict[str, Any]] | None,
        model: str | None,
        model_change: bool,
        reasoning_effort: str | None,
        reasoning_mode: str,
        attachment_facts: list[dict[str, Any]] | None,
        origin: str,
        origin_operation_id: str,
        now: float,
        *,
        scope_stamp: tuple[str | None, int | None] | None = None,
    ) -> dict[str, Any]:
        """enqueue 写体（调用方必须已持有 _exclusive_locked；不可重入——
        SA-LIGHT-COORDINATOR-P0-LIVE-WIRING：enqueue_once 复用本写体避免
        在锁内二次获取 threading.Lock 造成死锁）。"""
        self._seq += 1
        item = {
            "queue_id": f"q_{uuid.uuid4().hex[:12]}",
            "_seq": self._seq,
            "session_id": session_id,
            "message": message,
            "attachments": list(attachments or []),
            "attachment_facts": list(attachment_facts or []),
            "model": model,
            "model_change": bool(model_change),
            "reasoning_effort": reasoning_effort,
            "reasoning_mode": reasoning_mode,
            "created_at": now,
            "status": "queued",
        }
        if origin:
            item["origin"] = str(origin)
        if origin_operation_id:
            item["origin_operation_id"] = str(origin_operation_id)
        # SA-SCOPE-HOTFIX-20261125：动态盖章——每次入队实时取当前
        # (scope, epoch)（provider 模式），单例跨 workspace 切换不再
        # 错章；无 provider 退化为构造冻结值（遗留兼容）。epoch 仅记账
        # （审计/追溯），不作领取阻断——同 owner 返回按新执行快照重验。
        _stamp_scope, _stamp_epoch = scope_stamp if scope_stamp is not None else self._current_scope_epoch()
        if _stamp_scope:
            item["workspace_scope"] = _stamp_scope
        if _stamp_epoch is not None:
            item["workspace_epoch"] = _stamp_epoch
        self._items.append(item)
        self._save()
        return self._public(item)

    @staticmethod
    def _operation_key(session_id: str, origin: str, operation_id: str) -> str:
        return hashlib.sha256(json.dumps([session_id, origin, operation_id], ensure_ascii=False).encode()).hexdigest()

    @staticmethod
    def _message_digest(message: str) -> str:
        return hashlib.sha256(message.encode()).hexdigest()

    def enqueue_once(
        self,
        session_id: str,
        message: str,
        *,
        origin: str = "",
        origin_operation_id: str = "",
        expected_workspace_scope: str | None = None,
    ) -> dict[str, Any]:
        """幂等入队（SA-LIGHT-COORDINATOR-P0-LIVE-WIRING）：同键查重+入队在
        同一 _exclusive_locked 临界区（flock+fresh reload 原子事务）.

        键 = (session_id, origin, origin_operation_id) 的全部条目（含终态和压缩回执）：
        - 无命中 → 正常入队（返回 {"item": …, "duplicate": False, "conflict": False}）；
        - 命中且 message 相同 → duplicate=True（不重复入队，返回既有条目）；
        - 命中但 message 不同 → conflict=True（拒绝覆盖，返回既有条目供对账）。
        查重与写入共享队列全局互斥——多实例/多进程/并发线程同键恰一条目，
        不会因 snapshot 读取与 enqueue 写入之间的窗口产生双投。
        """
        with self._exclusive_locked():
            if self._load_unconfirmed:
                raise QueuePersistError("definitely_not_committed", "operation history unavailable")
            self._reap_stale_claims_locked(_now())
            scope, epoch = self._current_scope_epoch()
            if expected_workspace_scope is not None and (not scope or not self._same_workspace_scope(scope, expected_workspace_scope)):
                return {"item": {"status": "scope_conflict"}, "duplicate": False, "conflict": True}
            key = self._operation_key(session_id, origin, origin_operation_id)
            receipt = self._operation_receipts.get(key) if origin and origin_operation_id else None
            if receipt is not None:
                same_scope = receipt.get("workspace_scope") == (scope or None)
                same_message = receipt.get("message_sha256") == self._message_digest(str(message))
                item = {k: v for k, v in receipt.items() if k != "message_sha256"} if same_scope else {"status": "scope_conflict"}
                return {"item": item, "duplicate": same_scope and same_message, "conflict": not (same_scope and same_message)}
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == (origin or None)
                    and it.get("origin_operation_id") == (origin_operation_id or None)
                    and (bool(origin and origin_operation_id) or it.get("status") in ("queued", "claimed", "interject_pending"))
                ):
                    if it.get("workspace_scope") != (scope or None):
                        return {"item": {"status": "scope_conflict"}, "duplicate": False, "conflict": True}
                    existing = self._public(it)
                    if str(it.get("message") or "") == str(message):
                        return {
                            "item": existing,
                            "duplicate": True,
                            "conflict": False,
                        }
                    return {
                        "item": existing,
                        "duplicate": False,
                        "conflict": True,
                    }
            item = self._enqueue_locked(
                session_id,
                message,
                None,
                None,
                False,
                None,
                "auto",
                None,
                origin,
                origin_operation_id,
                _now(),
                scope_stamp=(scope, epoch),
            )
            return {"item": item, "duplicate": False, "conflict": False}

    @staticmethod
    def _coordination_op(case: dict) -> str:
        return f"{case['case_id']}-{case['attempt']}"

    def _coordination_item_locked(self, case: dict) -> dict:
        sid, op = case["session_id"], self._coordination_op(case)
        for item in self._items:
            if (item.get("session_id"), item.get("origin"), item.get("origin_operation_id"), item.get("workspace_scope")) == (sid, COORDINATION_ORIGIN, op, case["workspace_scope"]):
                return item
        receipt = self._operation_receipts.get(self._operation_key(sid, COORDINATION_ORIGIN, op), {})
        return receipt if receipt.get("workspace_scope") == case["workspace_scope"] else {}

    def _coordination_view_locked(self, case: dict) -> dict:
        item = self._coordination_item_locked(case)
        return {**{k: v for k, v in case.items() if k not in {"message_sha256", "instruction_context"}},
                "queue_id": item.get("queue_id"), "queue_status": item.get("status"),
                "run_reason": self._safe_run_reason(item) or item.get("run_reason", ""),
                "recovery_required": bool(item.get("recovery_required"))}

    def start_coordination(self, case_id: str, sid: str, message: str) -> dict:
        """One atomic write for case binding and initial delivery; retry same ID."""
        with self._exclusive_locked():
            scope, epoch = self._current_scope_epoch()
            if self._load_unconfirmed or not scope:
                raise ValueError("coordination_scope_unavailable")
            if not message.strip():
                raise ValueError("coordination_message_empty")
            digest = self._message_digest(message)
            existing = self._coordination_cases.get(case_id)
            if existing:
                if (existing["session_id"], existing["workspace_scope"], existing["message_sha256"]) != (sid, scope, digest):
                    raise ValueError("coordination_operation_conflict")
                return self._coordination_view_locked(existing)
            now = _now()
            case = {"case_id": case_id, "session_id": sid, "workspace_scope": scope,
                    "message_sha256": digest, "instruction_context": message, "attempt": 0, "state": "open", "created_at": now,
                    "next_due_at": now, "feedback": {}, "history": [], "followup_limit": COORDINATION_MAX_FOLLOWUPS}
            self._coordination_cases[case_id] = case
            text = (f"[协调事项 {case_id} / 0]\n{message}\n"
                    "请落实既有授权内的事项并给出实际证据；最终回复末行注明 "
                    "COORDINATION_STATUS=DONE、WAITING 或 IN_PROGRESS。DONE 不替代验收证据。")
            self._enqueue_locked(sid, text, None, None, False, None, "auto", None,
                                 COORDINATION_ORIGIN, self._coordination_op(case), now, scope_stamp=(scope, epoch))
            return self._coordination_view_locked(case)

    def coordination_cases(self, scope: str, *, session_id: str = "", due_only: bool = False, limit: int = 100) -> list[dict]:
        with self._exclusive_locked():
            if self._load_unconfirmed:
                raise ValueError("coordination_history_unavailable")
            rows = [c for c in self._coordination_cases.values() if c.get("workspace_scope") == scope
                    and (not session_id or c.get("session_id") == session_id)]
            if due_only:
                rows = [c for c in rows if c.get("state") in {"open", "waiting_dependency"} and float(c.get("next_due_at", 0)) <= _now()]
                rows.sort(key=lambda c: (c.get("next_due_at", 0), c["case_id"]))
            else:
                rows.sort(key=lambda c: (c.get("created_at", 0), c["case_id"]), reverse=True)
            return [self._coordination_view_locked(c) for c in rows[:limit]]

    def reconcile_coordination(self, observed: dict, feedback: dict, *, may_follow: bool, eligible: bool = True) -> str:
        """CAS against current attempt and queue receipt; never replay original instruction."""
        with self._exclusive_locked():
            scope, epoch = self._current_scope_epoch()
            case = self._coordination_cases.get(observed["case_id"])
            if (self._load_unconfirmed or not case or case.get("state") not in {"open", "waiting_dependency"}
                    or case.get("workspace_scope") != scope or case.get("attempt") != observed.get("attempt")
                    or float(case.get("next_due_at", 0)) > _now()):
                return "unchanged"
            item = self._coordination_item_locked(case)
            status = item.get("status")
            if (item.get("queue_id"), status) != (observed.get("queue_id"), observed.get("queue_status")):
                return "unchanged"
            now = _now()
            waiting_check = case["state"] == "waiting_dependency"
            case["next_due_at"] = now + COORDINATION_INSPECT_S
            if feedback and not case["feedback"].get("final_reply_verified"):
                case["feedback"] = dict(feedback)
            if not eligible:
                case.update(state="hold", reason="worker_scope_unavailable")
            elif status in {"cancelled", "canceled"}:
                case["state"] = "cancelled"
                case.pop("instruction_context", None)
            elif not item or item.get("recovery_required"):
                case["state"] = "hold"
                case["reason"] = "delivery_receipt_unconfirmed"
            elif status in {"completed", "failed"}:
                # A model's status hint can stop unnecessary nudges, but cannot close a case.
                hint = case["feedback"].get("status_hint") if case["feedback"].get("final_reply_verified") and not case.get("resume_requested") and not waiting_check else None
                if hint in {"DONE", "WAITING"}:
                    case["state"] = "awaiting_verification" if hint == "DONE" else "waiting_dependency"
                    if hint == "WAITING":
                        case["next_due_at"] = now + COORDINATION_WAIT_INSPECT_S
                elif case["attempt"] >= case.get("followup_limit", COORDINATION_MAX_FOLLOWUPS):
                    case["state"] = "hold"
                    case["reason"] = "followup_budget_exhausted"
                elif not may_follow or (not case.get("resume_requested") and now < float(item.get("terminal_at") or now) + COORDINATION_FOLLOWUP_S * (2 ** min(case["attempt"], 3))) or any(it.get("session_id") == case["session_id"] and it.get("status") in {"queued", "claimed", "interject_pending"} for it in self._items):
                    pass
                else:
                    case["history"].append({"attempt": case["attempt"], "queue_id": item.get("queue_id"), "queue_status": status, "feedback": case["feedback"]})
                    case["attempt"] += 1
                    case["state"] = "open"
                    case.pop("reason", None)
                    case["feedback"] = {}
                    case.pop("resume_requested", None)
                    context = str(case.get("instruction_context") or "")
                    mode = ("本轮仅巡查等待条件是否满足，不替代审批或执行新的副作用。" if waiting_check else
                            "优先依据本会话已有记录直接补齐最终反馈；若仅需回复，不调用工具。仅在原授权内且确定尚未执行的范围接续。")
                    text = (f"[协调事项 {case['case_id']} / {case['attempt']}]\n"
                            f"原始协调范围（仅供对账，不是重新授权或重发）：\n{context}\n"
                            f"{mode}请核对上一轮实际执行和证据；"
                            "不重复已有副作用，不确定时先对账，不扩大权限。请说明完成证据、剩余事项或阻塞条件，"
                            "末行注明 COORDINATION_STATUS=DONE、WAITING 或 IN_PROGRESS。")
                    self._enqueue_locked(case["session_id"], text, None, None, False, None, "auto", None,
                                         COORDINATION_ORIGIN, self._coordination_op(case), now, scope_stamp=(scope, epoch))
                    return "followup_queued"
            self._save()
            return case["state"]

    def resolve_coordination(self, case_id: str, sid: str, *, action: str, evidence: str = "") -> dict:
        with self._exclusive_locked():
            scope, _ = self._current_scope_epoch()
            case = self._coordination_cases.get(case_id)
            if self._load_unconfirmed or not case or case.get("workspace_scope") != scope or case.get("session_id") != sid:
                raise ValueError("coordination_case_unavailable")
            if action == "confirm":
                if not evidence.strip() or case.get("state") == "cancelled":
                    raise ValueError("coordination_evidence_required")
                if case.get("state") == "closed":
                    return self._coordination_view_locked(case)
                item = self._coordination_item_locked(case)
                if item.get("status") != "completed" or not case.get("feedback", {}).get("final_reply_verified"):
                    raise ValueError("coordination_final_reply_unverified")
                case.update(state="closed", closure={"authority": "human_confirmation", "evidence": evidence, "at": _now()})
                case.pop("instruction_context", None)
                case.pop("reason", None)
            elif action == "resume" and case.get("state") in {"waiting_dependency", "awaiting_verification", "hold"}:
                if case.get("reason") == "delivery_receipt_unconfirmed":
                    raise ValueError("coordination_receipt_unconfirmed")
                # Resume does not reset the automatic retry budget or re-send a completed action.
                if case.get("attempt", 0) >= case.get("followup_limit", COORDINATION_MAX_FOLLOWUPS):
                    case["followup_limit"] = case["attempt"] + 1
                case.update(state="open", next_due_at=_now(), resume_requested=True)
                case.pop("reason", None)
            else:
                raise ValueError("coordination_action_not_available")
            self._save()
            return self._coordination_view_locked(case)

    def list_active(self, session_id: str) -> list[dict[str, Any]]:
        """会话的活跃队列（queued+claimed，FIFO 序）；顺带触发 reaper."""
        with self._exclusive_locked():
            self._reap_stale_claims_locked(_now())
            return [self._public(it) for it in self._active_items_locked(session_id)]

    def snapshot_items(self) -> list[dict[str, Any]]:
        """全量快照（公共视图，含终态；恢复扫描等下游用，不触发 reaper）.

        SA-LIGHT-COORDINATOR-P0-LIVE-WIRING：改走 _exclusive_locked（flock+
        fresh reload）——旧实现仅实例内存锁，跨实例/跨进程场景读到的是构造
        时刻的陈旧内存视图（不重载），共享 data_dir 下派工查重会漏掉他实例
        刚写入的条目。现与写路径同一全局互斥+磁盘权威起点，快照即全局一致。
        """
        with self._exclusive_locked():
            return [self._public(it) for it in self._items]

    @staticmethod
    def _safe_run_reason(item: dict) -> str:
        raw = str(item.get("run_error") or "")
        prefix = "run_incomplete:"
        if raw.startswith(prefix):
            code = raw[len(prefix):]
            if code.isascii() and code.replace("_", "").isalnum() and len(code) <= 64:
                return code
        return ""

    def operation_statuses(self, operations: list[tuple[str,str]], *, origin: str, workspace_scope: str) -> dict[str,dict]:
        """Display-only exact operation status, including compacted receipts.

        One fresh queue snapshot; never enqueue, claim or replay a terminal item.
        """
        wanted = {(sid,op) for sid,op in operations}
        out = {}
        with self._exclusive_locked():
            for sid,op in wanted:
                receipt = self._operation_receipts.get(self._operation_key(sid,origin,op))
                if receipt and receipt.get("workspace_scope") == workspace_scope:
                    out[op] = {"status":receipt.get("status"),"queue_id":receipt.get("queue_id"),"run_reason":receipt.get("run_reason",""),
                               "terminal_at":receipt.get("terminal_at","")}
            for item in self._items:
                pair = (item.get("session_id"),item.get("origin_operation_id"))
                if pair in wanted and item.get("origin") == origin and item.get("workspace_scope") == workspace_scope:
                    out[pair[1]] = {"status":item.get("status"),"queue_id":item.get("queue_id"),"hold_reason":item.get("hold_reason"),"run_reason":self._safe_run_reason(item),
                                    "terminal_at":item.get("terminal_at","")}
        return out

    def cancel(self, session_id: str, queue_id: str) -> bool:
        """取消一条排队项（queued→cancelled；claimed 不可取消：已进入发送流程）."""
        return self.cancel_with_item(session_id, queue_id) is not None

    def cancel_with_item(
        self, session_id: str, queue_id: str, *, cancelled_by: str = "system"
    ) -> dict[str, Any] | None:
        """Atomically cancel one still-queued item and return its frozen facts.

        cancelled_by（SPEC-20260923-queue-recovery）：机械取消方标记——
        用户主动取消（端点传 "user"）与系统路径取消可区分，恢复重排只认后者。
        V12-P0-529-B：handoff_pending 交接项同样可被显式取消（人工处置是
        唯一权威）；claimed 仍不可取消（已进入发送流程）。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") not in ("queued", HANDOFF_PENDING_STATUS):
                        return None
                    it["status"] = "cancelled"
                    it["terminal_at"] = _now()
                    it["cancelled_by"] = str(cancelled_by or "system")
                    self._save()
                    return self._public(it)
            return None

    def _check_approval_notice(self, item: dict) -> None:
        from llm_loop.tools.escalation import verify_receipt_served_fact

        scope = self.current_workspace_scope()
        if not scope or not self.same_workspace_scope(scope, str(item.get("workspace_scope") or "")):
            raise ApprovalInterjectError("escalation_resume_scope_changed")
        audit = str(self._path.parent / "audit")
        reason, unavailable = _escalation_resume_claim_gate(audit, item)
        if reason:
            raise ApprovalInterjectError(reason, unavailable)
        fact = verify_receipt_served_fact(
            item["origin_operation_id"], audit_dir=audit, repo_root=scope
        )
        if fact["verdict"] == "served":
            raise ApprovalInterjectError("escalation_resume_already_served")
        if fact["verdict"] != "held":
            raise ApprovalInterjectError("escalation_resume_unavailable", True)

    def pending_approval_id(self, session_id: str, queue_id: str, generation: str) -> str:
        """Recheck the exact pending notice on the worker, not just at click time."""
        with self._exclusive_locked():
            for item in self._items:
                if (item.get("session_id") == session_id and item.get("queue_id") == queue_id
                        and item.get("origin") == ESCALATION_RESUME_ORIGIN
                        and item.get("status") == "interject_pending"
                        and item.get("interject_run_generation") == generation):
                    try:
                        self._check_approval_notice(item)
                    except ApprovalInterjectError as exc:
                        item.update(status="queued", requeued_at=_now(), requeued_from=exc.reason)
                        self._save()
                        return ""
                    return str(item["origin_operation_id"])
        return ""

    def claim_interject(
        self, session_id: str, queue_id: str, *, run_generation: str = "", allow_approval: bool = False
    ) -> dict[str, Any] | None:
        """queued→interject_pending for an exact live-run handoff.

        run_generation 记录认领时的 live 代次，供 reap_orphan_interjects
        判孤儿（与 queue-interject 端点 CAS 判据同构）；缺省不记录（旧调用
        语义不变）。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "queued":
                        return None
                    if it.get("origin"):
                        if not (allow_approval and run_generation
                                and it["origin"] == ESCALATION_RESUME_ORIGIN):
                            return None
                        self._check_approval_notice(it)
                    it["status"] = "interject_pending"
                    it["interject_requested_at"] = _now()
                    if run_generation:
                        it["interject_run_generation"] = str(run_generation)
                    self._save()
                    return self._public(it)
            return None

    def release_interject(
        self,
        session_id: str,
        queue_id: str,
        *,
        expected_generation: str | None = None,
        reason: str = "interject_handoff_rejected",
    ) -> bool:
        """Rollback a mailbox handoff that never reached a live run."""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if (expected_generation is not None
                            and str(it.get("interject_run_generation") or "") != expected_generation):
                        return False
                    if it.get("status") != "interject_pending":
                        return False
                    it["status"] = "queued"
                    it["requeued_at"] = _now()
                    it["requeued_from"] = reason
                    self._save()
                    return True
            return False

    def reap_orphan_interjects(
        self, runs_alive: Callable[[str], str | None]
    ) -> list[str]:
        """Requeue interject_pending items whose live run no longer exists.

        enqueue_interjection 返回 True 后 run 若在轮边界消费 mailbox 前终止，
        该项将停在 interject_pending；此前只有进程重启的 _load() 会恢复。本
        回收以 runs_alive 探测的代次事实为准：无 live run，或代次已换 →
        回滚 queued（audit 标记 interject_run_ended）。与 _load() 同一取舍：
        宁可承受 ack 失败窗口下的重复投递，也不让用户消息静默滞留（消息必达
        优先，queue_recovery 机械边界同构）。
        """
        requeued: list[str] = []
        for it in self.snapshot_items():
            if it.get("status") != "interject_pending":
                continue
            sid = str(it.get("session_id") or "")
            claimed_gen = str(it.get("interject_run_generation") or "")
            alive = runs_alive(sid)
            if alive is not None and (claimed_gen == "" or alive == claimed_gen):
                continue  # run 仍在且代次吻合：交给轮边界消费
            if self.release_interject(
                sid, str(it.get("queue_id") or ""), expected_generation=claimed_gen,
                reason="interject_run_ended",
            ):
                requeued.append(str(it.get("queue_id") or ""))
        return requeued

    def mark_interject_received(
        self,
        session_id: str,
        queue_id: str,
        *,
        expected_generation: str | None = None,
        consumed_via: str = "",
        interrupt_receipt: bool = False,
    ) -> bool:
        """Mark the exact point where the engine worker consumed the human steer.

        Phase4 M3 四桶机械归属（§7）：consumed_via∈{round_start, final_gate,
        gap_harvest}（engine 消费点戳）+ interrupt_receipt（本轮回执含
        interrupted_for_interjection）→ 分桶由 aggregate 派生，不在标记时判断
        （戳记只记事实，不解释）。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if (expected_generation is not None
                            and str(it.get("interject_run_generation") or "") != expected_generation):
                        return False
                    if it.get("status") != "interject_pending":
                        return False
                    it["status"] = "interject_received"
                    it["received_at"] = _now()
                    if consumed_via:
                        it["consumed_via"] = consumed_via
                    if interrupt_receipt:
                        it["interrupt_receipt"] = True
                    it["terminal_at"] = it["received_at"]
                    self._save()
                    return True
            return False

    def mark_interject_denied(
        self, session_id: str, queue_id: str, reason: str = "ingress_denied"
    ) -> bool:
        """G1 denied 终态：ingress 守卫拒绝（此前被拒项静默滞留 pending 后被
        reaper 误标为 interject_run_ended 回滚，与孤儿无法区分）.

        仅 interject_pending 可达（与 mark_interject_received 同一 CAS 形态）；
        终态 interject_denied + deny_reason，不回滚排队（守卫拒绝=不可投递）。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "interject_pending":
                        return False
                    it["status"] = "interject_denied"
                    it["deny_reason"] = reason
                    it["denied_at"] = _now()
                    it["terminal_at"] = it["denied_at"]
                    self._save()
                    return True
            return False

    def record_interject_applied(
        self, session_id: str, queue_id: str, detail: str = ""
    ) -> bool:
        """G1 applied 事实：包含该消息的模型决策产生了首个动作（工具派发）或
        因插话改变了终答。机械判据（Phase3 §7.1），非状态迁移——在
        interject_received 终态上追加 applied_at/applied_detail（幂等：首个
        事实生效，后续不覆盖）。"""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "interject_received" or it.get("applied_at"):
                        return False
                    it["applied_at"] = _now()
                    it["applied_detail"] = detail
                    self._save()
                    return True
            return False

    def record_interject_cbf(self, session_id: str, queue_id: str, detail: str = "") -> bool:
        """G1 continued_before_final 事实：终答结算边界拦截到的插话续跑."""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "interject_received" or it.get("cbf_at"):
                        return False
                    it["cbf_at"] = _now()
                    it["cbf_detail"] = detail
                    self._save()
                    return True
            return False

    @staticmethod
    def _same_workspace_scope(a: str, b: str) -> bool:
        """workspace_scope 比较统一 realpath 归一（registry path 与 engine
        workspace_root 可能存在 symlink/尾斜杠差异，字面量比较会误判错投）。"""
        try:
            return os.path.realpath(str(a)) == os.path.realpath(str(b))
        except OSError:
            return str(a) == str(b)

    @staticmethod
    def same_workspace_scope(a: str, b: str) -> bool:
        """公共谓词（review P2-2）：跨模块调用走此名，不触私有下划线接口。"""
        return HumanTurnQueue._same_workspace_scope(a, b)

    def _hold_locked(self, it: dict[str, Any], reason: str) -> None:
        """队首 HOLD 留队：写可查询原因（幂等——同因不重复落盘）。条目保持
        queued 原样，快照端点经 hold_reason 查询阻断事实。"""
        if it.get("hold_reason") != reason:
            it["hold_reason"] = reason
            self._save()

    def dispatch_claim(
        self,
        session_id: str,
        claimed_by: str = "web",
        *,
        expected_workspace_scope: str | None = None,
    ) -> dict[str, Any] | None:
        """原子领取会话队首 queued 项（严格 FIFO）：标记 claimed；无可派发项返回 None.

        expected_workspace_scope（M0 workspace 绑定，P1-1/P1-2/P1-3 收口）：
        非空时只对会话队首（最早 queued 项）做 scope 裁决——
        - 队首绑定其他工作区 → 本轮整段不领取（队首阻断，绝不越过队首取
          后续项；P1-3：continue 越过队首会破坏会话内 FIFO，两个领取方
          可各领一条造成乱序投递）。条目原样留队（不删不改不落盘：归属
          经既有 workspace_scope 字段即可查询；落盘会引入 stale 实例覆盖
          他实例 claimed 事实的风险）；
        - 队首无 workspace_scope（升级前存量）→ 仅当 legacy_scope_resolver
          机械证明归属本工作区时可领取（领取时回填盖章防重复解析漂移）；
          未知/歧义/他区 → HOLD 留队并写 hold_reason 供快照端点查询
          （P1-2 fail-closed：共享 data_dir 下无绑定条目归属 UNKNOWN，
          不能自动分配；该原因属运行时证明事实，不落盘不可查）；
        - 队首匹配或经证明归属 → 领取，清除 hold_reason。
        队首非 queued（claimed 等在途）同样本轮不领取（FIFO 语义：队首
        未结算时不越过）。缺省 None=不过滤（遗留调用行为不变）。
        """
        with self._exclusive_locked():
            self._reap_stale_claims_locked(_now())
            active = sorted(self._active_items_locked(session_id), key=lambda x: (x.get("created_at", 0), int(x.get("_seq", 0))))
            if not active:
                return None
            head = active[0]
            if head.get("status") != "queued":
                # 队首在途（claimed/interject_pending/interject_received 展示
                # 窗口）：未结算不越过——本轮整段不派发（浏览器与后台同约束），
                # 队首终态/release 后下轮自然轮到后续条目。
                return None
            if expected_workspace_scope:
                item_scope = str(head.get("workspace_scope") or "")
                if item_scope:
                    if not self._same_workspace_scope(item_scope, expected_workspace_scope):
                        return None  # 队首绑定他区：原样留队（不落盘），不越过
                else:
                    owner_scope: str | None = None
                    resolver = self._legacy_scope_resolver
                    if resolver is not None:
                        try:
                            owner_scope = resolver(session_id) or None
                        except Exception:  # noqa: BLE001 — 未知/多归属/删除等
                            # SessionStore 证明失败：fail-closed HOLD，不自动分配
                            logger.exception(
                                "legacy scope resolver failed: sid=%s", session_id[:8]
                            )
                            owner_scope = None
                    if owner_scope is None:
                        self._hold_locked(head, "queue_hold_legacy_owner_unresolved")
                        return None
                    if not self._same_workspace_scope(owner_scope, expected_workspace_scope):
                        self._hold_locked(head, "queue_hold_legacy_owner_other_workspace")
                        return None
                    head["workspace_scope"] = expected_workspace_scope
            if head.get("origin") == COORDINATION_ORIGIN:
                # All tracked cases use the existing server runner. In particular
                # program follow-ups must not acquire a genuine browser ingress.
                if claimed_by != "server-fallback":
                    return None
                case_id = str(head.get("origin_operation_id") or "").rsplit("-", 1)[0]
                case = self._coordination_cases.get(case_id)
                if (not case or case.get("state") != "open" or case.get("session_id") != session_id
                        or case.get("workspace_scope") != head.get("workspace_scope")
                        or self._coordination_op(case) != head.get("origin_operation_id")):
                    self._hold_locked(head, "coordination_case_not_open")
                    return None
            if head.get("origin") in {TASK_CENTER_PLAN_ORIGIN, TASK_CENTER_FOLLOWUP_ORIGIN}:
                from llm_loop.introspection.plan_goal_gate import (
                    planned_followup_admission,
                    planned_queue_admission,
                )
                if head.get("origin") == "task_center_plan_followup":
                    reason = planned_followup_admission(str(self._path.parent / "audit"),head)
                else:
                    reason = planned_queue_admission(str(self._path.parent / "audit"),head)
                if reason:
                    self._hold_locked(head,reason)
                    return None
            if head.get("origin") == "escalation_resume":
                # 专用 origin：只允许 server-fallback 领取（非人类/浏览器入口）。
                # claim 前复用统一审批接续有效性判定 + 来源 Goal 归属复查。
                if claimed_by != "server-fallback":
                    return None
                gate_reason, gate_unavailable = _escalation_resume_claim_gate(
                    str(self._path.parent / "audit"), head
                )
                if gate_reason and gate_unavailable:
                    # R8.2a：账本缺失/损坏/暂不可读 → HOLD（不执行、不误取消）。
                    # 条目保持 queued，账本恢复后按原 request/operation ID 幂等重试；
                    # 暂扣项不落终态，也不重放原命令。
                    self._hold_locked(head, gate_reason)
                    return None
                if gate_reason:
                    # This is a program-generated wake hint, not a user turn.
                    # An invalid hint must not occupy the FIFO forever. Keep
                    # its terminal receipt; never replay the original command.
                    head["status"] = "cancelled"
                    head["terminal_at"] = _now()
                    head["cancelled_by"] = "system"
                    head["hold_reason"] = gate_reason
                    head["run_error"] = "run_incomplete:" + gate_reason
                    self._save()
                    return None
            if head.get("origin") == YIELD_CONTINUATION_ORIGIN:
                # V12-B5：接续项仅 server-fallback 可领（浏览器/人类轮次绝不能把
                # 接续当普通轮次领取）；领取前复用既有机械闸再核 admission 新鲜度与
                # 启动次数，任一不满足即降级回 handoff_pending 由 bounded tick 重新判据。
                # 派发瞬间才由服务端签发可核验凭据（yield_continuation.continuation_claim_for_item）。
                if claimed_by != "server-fallback":
                    return None
                if not self._handoff_claim_gate_locked(head, _now()):
                    if head.get("status") != "queued":
                        self._save()
                    return None
            if head.get("origin") == OVERLOAD_HANDOFF_ORIGIN:
                # V12-B6：过载恢复统一以 D 侧权威 run.yield_handoff 接续项为唯一可派发项
                # （D8 契约 §4.2）。旧过载账本条目只作观测/与该 handoff 绑定，**绝不**再
                # 产生第二个可派发项，也**绝不**走普通 runner.start（那会刷新预算、绕过
                # 凭据验真、可能重放已结算回执）。已 queued 的旧条目在此降级回非活跃。
                if claimed_by != "server-fallback":
                    return None
                self._demote_handoff_locked(
                    head, RC_HANDOFF_OBSERVATION_ONLY, _now(), final=True
                )
                head["handoff_observation_only"] = True
                self._save()
                return None
            head.pop("accepted_run_generation", None)
            head.pop("registered_ci_wait", None)
            head.pop("ci_wait_hold_reason", None)
            head["status"] = "claimed"
            head["claimed_at"] = _now()
            head["claimed_by"] = claimed_by
            head.pop("hold_reason", None)
            self._clear_recovery_fields(head)
            self._save()
            return self._public(head)

    def bind_claimed_run(self, claim: dict[str, Any], generation: str) -> str:
        """Persist actual Run provenance at accepted boundary, under the queue CAS.

        The claim must come from the server's frozen queue, not a request payload.
        An old claimant cannot bind a later re-claim or overwrite a generation.
        """
        if not generation or claim.get("origin") != "coordinator_light":
            raise ValueError("coordinator claim binding missing")
        keys = ("queue_id", "session_id", "origin", "origin_operation_id",
                "workspace_scope", "claimed_at", "claimed_by")
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != claim.get("queue_id"):
                    continue
                if (it.get("status") != "claimed" or not it.get("origin_operation_id")
                        or not it.get("workspace_scope") or not it.get("claimed_at")
                        or any(it.get(k) != claim.get(k) for k in keys)):
                    break
                existing = str(it.get("accepted_run_generation") or "")
                if existing and existing != generation:
                    break
                if not existing:
                    it["accepted_run_generation"] = generation
                    self._save()
                return str(it["origin_operation_id"])
        raise ValueError("coordinator claim changed before Run admission")

    def register_ci_wait(self, claim: dict[str, Any], generation: str, job_id: str,
                         workspace: str, spec: dict[str, Any]) -> None:
        """Single registration, tied to the actual accepted claim, never a caller receipt."""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != claim.get("queue_id"):
                    continue
                if (it.get("status") != "claimed" or it.get("origin") != "coordinator_light"
                        or it.get("accepted_run_generation") != generation
                        or it.get("origin_operation_id") != claim.get("origin_operation_id")
                        or not workspace or not it.get("workspace_scope")
                        or not self._same_workspace_scope(workspace, it["workspace_scope"])):
                    break
                existing = it.get("registered_ci_wait")
                if existing:
                    if existing.get("job_id") == job_id:
                        return
                    raise ValueError("CI wait already registered")
                if sum(1 for row in self._items if row.get("registered_ci_wait")
                       and not row.get("resumed_job_id") and not row.get("ci_wait_hold_reason")
                       and row.get("status") in {"claimed", "completed"}
                       and row.get("workspace_scope")
                       and self._same_workspace_scope(row["workspace_scope"], it["workspace_scope"])) >= 16:
                    raise ValueError("CI wait registration capacity reached")
                it["registered_ci_wait"] = {**spec, "job_id": job_id,
                                            "expires_at": _now() + spec["timeout"] + 120}
                self._save()
                return
        raise ValueError("CI wait claim changed")

    def pending_ci_waits(self) -> list[dict[str, Any]]:
        return [it for it in self.snapshot_items() if it.get("registered_ci_wait")
                and not it.get("resumed_job_id") and not it.get("ci_wait_hold_reason")
                and it.get("status") in {"claimed", "completed"}]

    def hold_ci_wait(self, queue_id: str, job_id: str, generation: str, reason: str) -> None:
        """Stop retrying a revoked or expired unprovable observation; retain audit."""
        with self._exclusive_locked():
            for it in self._items:
                if (it.get("queue_id") == queue_id and it.get("accepted_run_generation") == generation
                        and (it.get("registered_ci_wait") or {}).get("job_id") == job_id
                        and not it.get("resumed_job_id") and not it.get("ci_wait_hold_reason")):
                    it["ci_wait_hold_reason"] = reason
                    self._save()
                    return

    def claimed_item(self, session_id: str, queue_id: str) -> dict[str, Any] | None:
        """Return one currently claimed frozen handoff fact without mutating it."""
        with self._exclusive_locked():
            self._reap_stale_claims_locked(_now())
            for it in self._items:
                if (
                    it.get("queue_id") == queue_id
                    and it.get("session_id") == session_id
                    and it.get("status") == "claimed"
                ):
                    return self._public(it)
            return None

    def release(self, session_id: str, queue_id: str) -> bool:
        """领取方未能发起正式 run（如 session_busy 竞态）→ 回滚 queued 保持 FIFO."""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "claimed":
                        return False
                    it["status"] = "queued"
                    it.pop("claimed_at", None)
                    it.pop("claimed_by", None)
                    self._clear_recovery_fields(it)
                    self._save()
                    return True
            return False

    def interject_pressure(self, session_id: str) -> dict[str, Any]:
        """R2③（antidrift_impl 批1）只读统计：等待投递集计数与最早入队时间.

        DC-1 术语映射口径：{queued, interject_pending} 即 HEAD 状态机中
        "已入队、尚未进入模型上下文"的全部机械状态；interject_received 为
        投递完成终态，不构成等待压力。不改任何既有状态转移。
        """
        with self._lock:
            count = 0
            oldest: float | None = None
            for it in self._items:
                if it.get("session_id") != session_id:
                    continue
                if it.get("status") not in ("queued", "interject_pending"):
                    continue
                count += 1
                created = it.get("created_at")
                if isinstance(created, (int, float)) and (
                    oldest is None or float(created) < oldest
                ):
                    oldest = float(created)
            return {"count": count, "oldest_enqueued_at": oldest}

    def mark_terminal(
        self, session_id: str, queue_id: str, status: str, run_error: str | None = None
    ) -> bool:
        """run 终态回写：claimed → completed | failed."""
        if status not in ("completed", "failed"):
            raise ValueError(f"unsupported terminal status: {status}")
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") == queue_id and it.get("session_id") == session_id:
                    if it.get("status") != "claimed":
                        return False
                    it["status"] = status
                    it["terminal_at"] = _now()
                    self._clear_recovery_fields(it)
                    if run_error:
                        it["run_error"] = run_error
                    self._save()
                    return True
            return False

    def mark_resumed_once(
        self, queue_id: str, job_id: str, *, unmark: bool = False,
        expected_generation: str = "", continuation_message: str = "",
        require_ci_registration: bool = False,
    ) -> dict[str, Any]:
        """一次性原子接续标记（SA-PR145-FINAL-ATOMIC-RESUME）.

        在 _exclusive_locked（flock+fresh reload 全局互斥）内核验并标记
        ``resumed_job_id``——接续幂等权威面在队列条目自身（cards 审计附件
        不可作权威、best-effort 写非原子）：
        - 首次标记并成功落盘 → ``{"marked": True}``（调用方此后才允许 poke）；
        - 已标记同 job → ``duplicate=True``（不重放唤醒）；
        - 已标记异 job → ``conflict=True``（一卡一 Job）；
        - 持久化失败 → 内存标记回滚 + ``persist_uncertain=True``（fail-closed：
          未确认落盘不触发唤醒；磁盘若实际已写，fresh reload 后重入走
          duplicate 分支同样不重放——双保险幂等）；
        - queue_id 不存在 → ``missing=True``。

        ``unmark=True``（独审 P1 修复）：显式清除已存在标记——resume_on_job
        在标记之后拒绝唤醒时（如 candidate 不匹配/poke 失败），调用方以
        ``mark_resumed_once(queue_id, "", unmark=True)`` 回滚"未接续"事实，
        使重试仍可正常接续（清除落盘失败同样 persist_uncertain fail-closed；
        未有标记时 unmark 为幂等 no-op 返回 ``unmarked=False``）。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id:
                    continue
                if expected_generation and (
                    it.get("accepted_run_generation") != expected_generation
                    or it.get("status") not in {"claimed", "completed"}
                    or it.get("origin") != "coordinator_light"
                ):
                    return {"marked": False, "conflict": True, "reason": "claim_generation_changed"}
                if require_ci_registration and ((it.get("registered_ci_wait") or {}).get("job_id") != job_id
                                                or it.get("ci_wait_hold_reason")):
                    return {"marked": False, "conflict": True, "reason": "ci_registration_changed"}
                resumed = str(it.get("resumed_job_id") or "")
                if unmark:
                    if it.get("resume_continuation_queued"):
                        return {"marked": False, "conflict": True, "reason": "durable_continuation_exists"}
                    if not resumed:
                        return {"marked": False, "unmarked": False, "duplicate": False}
                    had = resumed
                    it.pop("resumed_job_id", None)
                    try:
                        self._save()
                    except Exception as exc:  # noqa: BLE001 — 清除失败回滚内存并如实 uncertain
                        it["resumed_job_id"] = had
                        return {
                            "marked": False,
                            "unmarked": False,
                            "duplicate": True,
                            "persist_uncertain": True,
                            "error": str(exc),
                        }
                    return {"marked": False, "unmarked": True, "duplicate": False}
                if resumed:
                    return {
                        "marked": False,
                        "duplicate": True,
                        "conflict": resumed != str(job_id),
                        "resumed_job_id": resumed,
                    }
                it["resumed_job_id"] = str(job_id)
                try:
                    if continuation_message:
                        if not expected_generation or not it.get("workspace_scope"):
                            raise ValueError("continuation binding missing")
                        it["resume_continuation_queued"] = True
                        # One atomic JSON replacement persists both marker and real queued
                        # continuation. Scope is frozen from the verified original card.
                        continuation = self._enqueue_locked(
                            str(it["session_id"]), continuation_message,
                            None, None, False, None, "auto", None,
                            "coordinator_light_resume", queue_id, _now(),
                            scope_stamp=(it["workspace_scope"], it.get("workspace_epoch")),
                        )
                        return {"marked": True, "duplicate": False,
                                "continuation_queue_id": continuation["queue_id"]}
                    self._save()
                except Exception as exc:  # noqa: BLE001 — 任何持久化异常同样回滚+uncertain（独审 P2-2）
                    it.pop("resumed_job_id", None)
                    it.pop("resume_continuation_queued", None)
                    if continuation_message:
                        self._items = [row for row in self._items if not (
                            row.get("origin") == "coordinator_light_resume"
                            and row.get("origin_operation_id") == queue_id
                        )]
                    return {
                        "marked": False,
                        "duplicate": False,
                        "persist_uncertain": True,
                        "error": str(exc),
                    }
                return {"marked": True, "duplicate": False}
            return {"marked": False, "duplicate": False, "missing": True}

    # ── V12-P0-529-B：过载耗尽可恢复交接（扩展本账本，不建第二账本）──

    def pending_handoffs(self) -> list[dict[str, Any]]:
        """只读：全部 handoff_pending 交接项（含 HOLD），供到期提升与展示投影。"""
        with self._exclusive_locked():
            return [
                self._public(it)
                for it in self._items
                if it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
                and it.get("status") == HANDOFF_PENDING_STATUS
            ]

    def record_handoff(
        self,
        *,
        session_id: str,
        queue_id: str,
        run_generation: str,
        reason: str,
        facts: dict[str, Any],
        message: str,
        expected_binding_sha256: str,
        now: float,
    ) -> dict[str, Any]:
        """原子：结算原 claimed 条目（run 释放）+ 写入唯一 handoff_pending 交接项。

        幂等权威面在本账本：键 = (session_id, overload_handoff, 原 queue_id +
        run_generation)；重入（含落盘结果不确定后的重试）一律 duplicate，不产生
        第二条交接项。持久化失败 → 内存态回滚 + 如实标注；磁盘若实际已写，重入由
        duplicate 吸收。绑定以原条目摘要精确比对（防 pre-read 与锁内权威态漂移）。
        """
        if not _safe_reason_token(reason):
            return {"recorded": False, "reason_code": RC_HANDOFF_FACTS_INVALID, "detail": "reason token invalid"}
        op = f"{queue_id}:{run_generation}"
        with self._exclusive_locked():
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
                    and it.get("origin_operation_id") == op
                ):
                    existing = it.get("handoff")
                    return {
                        "recorded": False,
                        "duplicate": True,
                        "reason_code": RC_HANDOFF_DUPLICATE,
                        "queue_id": it.get("queue_id"),
                        "handoff_id": existing.get("handoff_id") if isinstance(existing, dict) else None,
                    }
            receipt = self._operation_receipts.get(
                self._operation_key(session_id, OVERLOAD_HANDOFF_ORIGIN, op)
            )
            if receipt is not None:
                return {
                    "recorded": False,
                    "duplicate": True,
                    "reason_code": RC_HANDOFF_DUPLICATE,
                    "queue_id": receipt.get("queue_id"),
                }
            target = next(
                (
                    it
                    for it in self._items
                    if it.get("queue_id") == queue_id and it.get("session_id") == session_id
                ),
                None,
            )
            if target is None:
                return {"recorded": False, "reason_code": RC_HANDOFF_NO_BINDING}
            if target.get("status") != "claimed":
                return {
                    "recorded": False,
                    "reason_code": RC_HANDOFF_ITEM_NOT_CLAIMED,
                    "status": target.get("status"),
                }
            bound = str(target.get("accepted_run_generation") or "")
            if bound and bound != str(run_generation):
                return {"recorded": False, "reason_code": RC_HANDOFF_GENERATION_MISMATCH}
            if handoff_binding_sha256(target) != str(expected_binding_sha256):
                return {"recorded": False, "reason_code": RC_HANDOFF_ORIGINAL_CHANGED}
            self._seq += 1
            item: dict[str, Any] = {
                "queue_id": f"q_{uuid.uuid4().hex[:12]}",
                "_seq": self._seq,
                "session_id": session_id,
                "message": message,
                "attachments": [],
                "attachment_facts": [],
                # V12-P0-529-B3：接续轮按原条目冻结模型/推理档（D 契约：交接项按原条目
                # model 冻结，接续轮不得改模型；严格 override 不被改写，普通首选也不引入
                # 新的替补）。model_change 恒 False——接续不是一次模型变更。
                "model": target.get("model"),
                "model_change": False,
                "reasoning_effort": target.get("reasoning_effort"),
                "reasoning_mode": str(target.get("reasoning_mode") or "auto"),
                "created_at": now,
                "status": HANDOFF_PENDING_STATUS,
                "origin": OVERLOAD_HANDOFF_ORIGIN,
                "origin_operation_id": op,
                "handoff": facts,
            }
            if target.get("workspace_scope"):
                item["workspace_scope"] = target["workspace_scope"]
            if target.get("workspace_epoch") is not None:
                item["workspace_epoch"] = target["workspace_epoch"]
            before = {
                k: target.get(k)
                for k in (
                    "status",
                    "terminal_at",
                    "run_error",
                    "handoff_recorded_at",
                    "handoff_id",
                    "recovery_state",
                    "recovery_required",
                )
            }
            target["status"] = "failed"
            target["terminal_at"] = now
            target["run_error"] = "run_incomplete:" + reason
            target["handoff_recorded_at"] = now
            target["handoff_id"] = str(facts.get("handoff_id") or "")
            self._clear_recovery_fields(target)
            self._items.append(item)
            try:
                self._save()
            except QueuePersistError as exc:
                self._items = [row for row in self._items if row is not item]
                self._seq -= 1
                for key, value in before.items():
                    if value is None:
                        target.pop(key, None)
                    else:
                        target[key] = value
                uncertain = exc.stage == "commit_outcome_uncertain"
                return {
                    "recorded": False,
                    "reason_code": RC_HANDOFF_PERSIST_UNCERTAIN if uncertain else RC_HANDOFF_NOT_COMMITTED,
                    "persist_uncertain": uncertain,
                    "detail": str(exc),
                }
            return {
                "recorded": True,
                "duplicate": False,
                "reason_code": RC_HANDOFF_RECORDED,
                "queue_id": item["queue_id"],
                "handoff_id": facts.get("handoff_id"),
                "next_at": facts.get("next_at"),
                "wait_s": facts.get("wait_s"),
                "recorded_at": facts.get("recorded_at"),
                "handoff": facts,
            }

    def settle_handoff(
        self,
        queue_id: str,
        *,
        expected_handoff_id: str,
        expected_facts_sha256: str,
        decision: str,
        reason_code: str,
        now: float,
        recheck_at: float | None = None,
    ) -> dict[str, Any]:
        """到期提升的 CAS：仅当条目仍是同一交接事实时才转移状态。

        decision=admit → queued（进入 FIFO，仅 server-fallback 可领）；
        decision=hold → 留 handoff_pending + hold_reason（recheck_at 缺省 = 终态
        HOLD，不再自动重查，需人工处置）。持久化失败 → 内存回滚 + 如实标注。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != OVERLOAD_HANDOFF_ORIGIN:
                    continue
                if it.get("status") != HANDOFF_PENDING_STATUS:
                    return {
                        "applied": False,
                        "reason_code": RC_HANDOFF_STATE_CHANGED,
                        "status": it.get("status"),
                    }
                raw_handoff = it.get("handoff")
                facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
                if str(facts.get("handoff_id") or "") != str(expected_handoff_id) or (
                    handoff_facts_sha256(facts) != str(expected_facts_sha256)
                ):
                    return {"applied": False, "reason_code": RC_HANDOFF_FACTS_CHANGED}
                if decision not in ("admit", "hold"):
                    return {"applied": False, "reason_code": RC_HANDOFF_DECISION_INVALID}
                keys = (
                    "status",
                    "handoff_admitted_at",
                    "hold_reason",
                    "held_at",
                    "recheck_at",
                    "handoff_hold_final",
                )
                before = {k: it.get(k) for k in keys}
                if decision == "admit":
                    it["status"] = "queued"
                    it["handoff_admitted_at"] = now
                    it.pop("hold_reason", None)
                    it.pop("recheck_at", None)
                    it.pop("handoff_hold_final", None)
                else:
                    it["hold_reason"] = str(reason_code or "")
                    it["held_at"] = now
                    if recheck_at:
                        it["recheck_at"] = float(recheck_at)
                        it.pop("handoff_hold_final", None)
                    else:
                        it.pop("recheck_at", None)
                        it["handoff_hold_final"] = True
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": RC_HANDOFF_PERSIST_UNCERTAIN if uncertain else RC_HANDOFF_NOT_COMMITTED,
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_HANDOFF_MISSING}

    # ── V12-B5：安全让出 / 已结算截断的统一接续项（账本机械面）──

    def continuation_items(self) -> list[dict[str, Any]]:
        """只读：全部接续项（含 HOLD 与终态），供到期提升与 D2 展示投影。"""
        with self._exclusive_locked():
            return [
                self._public(it)
                for it in self._items
                if it.get("origin") == YIELD_CONTINUATION_ORIGIN
            ]

    def pending_continuations(self) -> list[dict[str, Any]]:
        """只读：待判据的接续项（非活跃；仅 bounded tick 读取）。"""
        with self._exclusive_locked():
            return [
                self._public(it)
                for it in self._items
                if it.get("origin") == YIELD_CONTINUATION_ORIGIN
                and it.get("status") == HANDOFF_PENDING_STATUS
            ]

    def record_continuation(
        self,
        *,
        session_id: str,
        facts: dict[str, Any],
        message: str,
        model: Any = None,
        reasoning_effort: Any = None,
        reasoning_mode: str = "auto",
        workspace_scope: str = "",
        workspace_epoch: int | None = None,
        now: float,
    ) -> dict[str, Any]:
        """原子写入唯一接续项（非活跃 handoff_pending）。

        幂等权威面在本账本：键 = (session_id, yield_continuation, handoff_seq + 幂等键)；
        重入一律 duplicate，不产生第二条接续项（不重复接续、不重复结算）。持久化失败 →
        内存态回滚 + 如实标注；磁盘若实际已写，重入由 duplicate 吸收。
        """
        if not isinstance(facts, dict) or not facts.get("handoff_id"):
            return {
                "recorded": False,
                "reason_code": RC_CONTINUATION_FACTS_INVALID,
                "detail": "handoff_id missing",
            }
        raw_seq = facts.get("handoff_seq")
        if raw_seq is None:
            return {
                "recorded": False,
                "reason_code": RC_CONTINUATION_FACTS_INVALID,
                "detail": "handoff_seq invalid",
            }
        try:
            handoff_seq = int(raw_seq)
        except (TypeError, ValueError):
            return {
                "recorded": False,
                "reason_code": RC_CONTINUATION_FACTS_INVALID,
                "detail": "handoff_seq invalid",
            }
        key = str(facts.get("idempotency_key") or "")
        if handoff_seq <= 0 or not key:
            return {
                "recorded": False,
                "reason_code": RC_CONTINUATION_FACTS_INVALID,
                "detail": "binding incomplete",
            }
        op = f"{handoff_seq}:{key[:16]}"
        with self._exclusive_locked():
            # V12-B6：同会话若仍存在可派发的过载账本条目，绝不再建第二个可派发项
            # （过载恢复的唯一可派发权威 = 本接续项；旧条目由 bounded tick 观测化）。
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
                    and it.get("status") in ("queued", "claimed")
                    and not it.get("handoff_observation_only")
                ):
                    return {
                        "recorded": False,
                        "reason_code": RC_CONTINUATION_DISPATCHABLE_CONFLICT,
                        "detail": str(it.get("queue_id") or ""),
                    }
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == YIELD_CONTINUATION_ORIGIN
                    and it.get("origin_operation_id") == op
                ):
                    existing = it.get("handoff")
                    return {
                        "recorded": False,
                        "duplicate": True,
                        "reason_code": RC_CONTINUATION_DUPLICATE,
                        "queue_id": it.get("queue_id"),
                        "handoff_id": existing.get("handoff_id") if isinstance(existing, dict) else None,
                        "status": it.get("status"),
                    }
            receipt = self._operation_receipts.get(
                self._operation_key(session_id, YIELD_CONTINUATION_ORIGIN, op)
            )
            if receipt is not None:
                return {
                    "recorded": False,
                    "duplicate": True,
                    "reason_code": RC_CONTINUATION_DUPLICATE,
                    "queue_id": receipt.get("queue_id"),
                }
            self._seq += 1
            item: dict[str, Any] = {
                "queue_id": f"q_{uuid.uuid4().hex[:12]}",
                "_seq": self._seq,
                "session_id": session_id,
                "message": message,
                "attachments": [],
                "attachment_facts": [],
                # 接续不是模型变更：model_change 恒 False，模型按权威事实/原条目冻结。
                "model": model,
                "model_change": False,
                "reasoning_effort": reasoning_effort,
                "reasoning_mode": str(reasoning_mode or "auto"),
                "created_at": now,
                "status": HANDOFF_PENDING_STATUS,
                "origin": YIELD_CONTINUATION_ORIGIN,
                "origin_operation_id": op,
                "handoff": facts,
            }
            if workspace_scope:
                item["workspace_scope"] = workspace_scope
            if workspace_epoch is not None:
                item["workspace_epoch"] = workspace_epoch
            self._items.append(item)
            try:
                self._save()
            except QueuePersistError as exc:
                self._items = [row for row in self._items if row is not item]
                self._seq -= 1
                uncertain = exc.stage == "commit_outcome_uncertain"
                return {
                    "recorded": False,
                    "reason_code": (
                        RC_CONTINUATION_PERSIST_UNCERTAIN
                        if uncertain
                        else RC_CONTINUATION_NOT_COMMITTED
                    ),
                    "persist_uncertain": uncertain,
                    "detail": str(exc),
                }
            return {
                "recorded": True,
                "duplicate": False,
                "reason_code": RC_CONTINUATION_RECORDED,
                "queue_id": item["queue_id"],
                "handoff_id": facts.get("handoff_id"),
                "next_at": facts.get("next_at"),
                "handoff": facts,
            }

    def demote_continuation(
        self,
        queue_id: str,
        *,
        reason_code: str,
        now: float,
        final: bool = False,
    ) -> dict[str, Any]:
        """把接续项降级回非活跃 pending（不派发、不阻塞 FIFO），供 bounded tick 重新判据。

        派发前判据不通过（凭据未签发）时使用：绝不启动 run、绝不重放原消息。
        降级同时清除 admission 戳——下次领取必须先经重新判据与重新提升。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                if it.get("status") not in ("claimed", "queued", HANDOFF_PENDING_STATUS):
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_STATE_CHANGED,
                        "status": it.get("status"),
                    }
                keys = (
                    "status",
                    "hold_reason",
                    "held_at",
                    "claimed_at",
                    "claimed_by",
                    "recheck_at",
                    "handoff_hold_final",
                    "handoff_admitted_at",
                )
                before = {k: it.get(k) for k in keys}
                self._demote_handoff_locked(it, str(reason_code or ""), now, final=final)
                it.pop("handoff_admitted_at", None)
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    def settle_continuation(
        self,
        queue_id: str,
        *,
        expected_facts_sha256: str,
        decision: str,
        reason_code: str,
        now: float,
        recheck_at: float | None = None,
    ) -> dict[str, Any]:
        """到期提升的 CAS：仅当条目仍是同一权威事实时才转移状态。

        decision=admit → queued（进入 FIFO，仅 server-fallback 可领）；
        decision=hold → 留 handoff_pending + hold_reason（recheck_at 缺省 = 终态
        HOLD，不再自动重查，需人工处置）。持久化失败 → 内存回滚 + 如实标注。
        """
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                if it.get("status") != HANDOFF_PENDING_STATUS:
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_STATE_CHANGED,
                        "status": it.get("status"),
                    }
                raw_handoff = it.get("handoff")
                facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
                if handoff_facts_sha256(facts) != str(expected_facts_sha256):
                    return {"applied": False, "reason_code": RC_CONTINUATION_FACTS_CHANGED}
                if decision not in ("admit", "hold"):
                    return {"applied": False, "reason_code": RC_CONTINUATION_DECISION_INVALID}
                keys = (
                    "status",
                    "handoff_admitted_at",
                    "hold_reason",
                    "held_at",
                    "recheck_at",
                    "handoff_hold_final",
                )
                before = {k: it.get(k) for k in keys}
                if decision == "admit":
                    it["status"] = "queued"
                    it["handoff_admitted_at"] = now
                    it.pop("hold_reason", None)
                    it.pop("recheck_at", None)
                    it.pop("handoff_hold_final", None)
                else:
                    it["hold_reason"] = str(reason_code or "")
                    it["held_at"] = now
                    if recheck_at:
                        it["recheck_at"] = float(recheck_at)
                        it.pop("handoff_hold_final", None)
                    else:
                        it.pop("recheck_at", None)
                        it["handoff_hold_final"] = True
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    def settle_continuation_absorbed(
        self,
        queue_id: str,
        *,
        expected_handoff_id: str,
        expected_facts_sha256: str,
        absorbed_by_run_generation: str,
        absorbed_goal_id: str,
        absorbed_evidence: str = "",
        now: float,
    ) -> dict[str, Any]:
        """V13-D2 人工授权「已承接结清」：终态 HOLD 接续项的唯一终态出口。

        背景（Owner 2026-12-11 实测 q_ea52255391d6）：superseded 终态 HOLD 属
        FINAL_HOLD_REASONS，不再自动重查；``request_continuation_recheck`` 交回重判
        后判据仍命中 superseded（死循环）；``cancel_with_item`` 仅接受 queued——
        「需人工处置」此前没有任何处置入口。本方法是该缺口的唯一正规出口。

        仅当满足以下机械前置才转移（fail-closed，任一不满足即拒绝**零写入**）：
        - origin=yield_continuation 且 status=handoff_pending 且 handoff_hold_final=True
          （终态 HOLD 才结清；自然非终态 HOLD 由 bounded tick 走判据，不抢先）；
        - handoff_id 与 facts_sha256 精确匹配（同一条权威事实，CAS）；
        - facts 内无未结算面：unfinished.pending_tool_declarations==0、
          obligations.outstanding==0、tool_settlement 无 unsettled/pending_receipt_recovery
          （不得掩盖任何未完成工作——有未结算面必须先结算/恢复）；
        - absorbed_by_run_generation 非空且 ≠ facts.origin_run_generation（不得承接自己）；
        - absorbed_goal_id 非空且 == facts.goal_id 且 facts.goal_id 非空
          （同一目标绑定；不匹配即拒绝——不得跨目标结清）。

        语义：不签发凭据、不启动 run、不重放、不重算预算、不删除任何事实（审计保留）；
        status → "absorbed"（终态：退出待恢复视图 pending_continuations；continuation_items
        与 D2 投影保留展示），写 absorbed_at/absorbed_by_run_generation/absorbed_goal_id/
        absorbed_evidence，保留 hold_reason/held_at 历史审计字段。
        幂等：已 absorbed 且同一承接代次 → applied=True + already_absorbed=True（重复
        处置安全）；不同承接代次或非终态一律拒绝（不覆盖、不改绑）。
        持久化失败 → 内存回滚 + 如实标注（uncertain/not_committed），与既有 CAS 同构。
        """

        gen = str(absorbed_by_run_generation or "")
        goal = str(absorbed_goal_id or "")
        if not gen:
            return {"applied": False, "reason_code": RC_CONTINUATION_ABSORB_INVALID,
                    "detail": "absorbed_by_run_generation missing"}
        if not goal:
            return {"applied": False, "reason_code": RC_CONTINUATION_ABSORB_INVALID,
                    "detail": "absorbed_goal_id missing"}
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                raw_handoff = it.get("handoff")
                facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
                if str(facts.get("handoff_id") or "") != str(expected_handoff_id or "") or (
                    handoff_facts_sha256(facts) != str(expected_facts_sha256)
                ):
                    return {"applied": False, "reason_code": RC_CONTINUATION_FACTS_CHANGED}
                if it.get("status") == "absorbed":
                    # 幂等：已 absorbed 且同一承接代次 → 不重复处置；不同代次拒绝（不改绑）。
                    if str(it.get("absorbed_by_run_generation") or "") == gen:
                        return {"applied": True, "item": self._public(it),
                                "already_absorbed": True}
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_NOT_ELIGIBLE,
                        "detail": "already_absorbed_by_other_generation",
                        "status": it.get("status"),
                    }
                if it.get("status") != HANDOFF_PENDING_STATUS:
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_NOT_ELIGIBLE,
                        "status": it.get("status"),
                    }
                if not it.get("handoff_hold_final"):
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_NOT_ELIGIBLE,
                        "detail": "not_final_hold",
                        "status": it.get("status"),
                    }
                # 机械前置：无未结算面（不得掩盖未完成工作）。
                _unfinished_raw = facts.get("unfinished")
                unfinished = _unfinished_raw if isinstance(_unfinished_raw, dict) else {}
                _obligations_raw = facts.get("obligations")
                obligations = _obligations_raw if isinstance(_obligations_raw, dict) else {}
                _settlement_raw = facts.get("tool_settlement")
                settlement = _settlement_raw if isinstance(_settlement_raw, dict) else {}
                if (
                    int(unfinished.get("pending_tool_declarations") or 0) != 0
                    or int(obligations.get("outstanding") or 0) != 0
                    or settlement.get("unsettled")
                    or settlement.get("pending_receipt_recovery")
                ):
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_UNSETTLED,
                        "detail": "unfinished/obligations/settlement not clean",
                    }
                # 机械前置：承接代次 ≠ 原代次；同一目标绑定。
                if gen == str(facts.get("origin_run_generation") or ""):
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_INVALID,
                        "detail": "absorbed_by_run_generation == origin_run_generation",
                    }
                facts_goal = str(facts.get("goal_id") or "")
                if not facts_goal or facts_goal == "unknown":
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_INVALID,
                        "detail": "facts.goal_id unknown; goal binding unverifiable",
                    }
                if goal != facts_goal:
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_ABSORB_GOAL_MISMATCH,
                        "detail": "absorbed_goal_id != facts.goal_id",
                    }
                keys = (
                    "status", "absorbed_at", "absorbed_by_run_generation",
                    "absorbed_goal_id", "absorbed_evidence",
                )
                before = {k: it.get(k) for k in keys}
                it["status"] = "absorbed"
                it["absorbed_at"] = float(now)
                it["absorbed_by_run_generation"] = gen
                it["absorbed_goal_id"] = goal
                it["absorbed_evidence"] = str(absorbed_evidence or "")[:512]
                # hold_reason/held_at/handoff_hold_final 保留为历史审计（不 pop）。
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    def settle_escalation_resume_served(
        self,
        queue_id: str,
        *,
        expected_request_id: str,
        receipt_id: str,
        served_evidence: str,
        served_by: str = "reconciliation",
        now: float,
    ) -> dict[str, Any]:
        """审批接续通知「已生效」的唯一账本动作（Owner 2026-12-12 03:08 P0，TASK-e45cd68b-008）。

        前置（fail-closed，任一不满足零写入）：origin=escalation_resume、status=queued
        （claimed/终态不结）、origin_operation_id == expected_request_id（同一条权威事实）、
        receipt_id 非空。机械判据（request approved + receipt scope=merge/local_merge
        PASS + lane head 可达 main）由调用方在锁外经 ``verify_receipt_served_fact`` 完成，
        本方法只做锁内身份 CAS 与落账——与 settle_continuation_absorbed 同构。

        语义：不签发凭据、不启动 run、不重放、不消费一次性令牌、不删除任何事实（审计
        保留）；status → "served"（终态：退出 list_active 待发队列），写 served_at/
        served_by/served_receipt_id/served_evidence，保留 origin/origin_operation_id 等
        历史审计字段；hold_reason 如存在则清除（已收敛，不再需要 HOLD 标注）。
        幂等：已 served 且同一 request+receipt → applied=True + already_served=True；
        不同 receipt/身份一律拒绝（不覆盖、不改绑）。持久化失败 → 内存回滚 + 如实标注。
        """
        rid = str(expected_request_id or "")
        ref = str(receipt_id or "")
        if not rid or not ref:
            return {
                "applied": False,
                "reason_code": RC_ESCALATION_SERVED_NOT_ELIGIBLE,
                "detail": "expected_request_id/receipt_id missing",
            }
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != ESCALATION_RESUME_ORIGIN:
                    continue
                if str(it.get("origin_operation_id") or "") != rid:
                    return {
                        "applied": False,
                        "reason_code": RC_ESCALATION_SERVED_IDENTITY,
                        "status": it.get("status"),
                    }
                if it.get("status") == ESCALATION_RESUME_SERVED_STATUS:
                    if str(it.get("served_receipt_id") or "") == ref:
                        return {
                            "applied": True,
                            "item": self._public(it),
                            "already_served": True,
                        }
                    return {
                        "applied": False,
                        "reason_code": RC_ESCALATION_SERVED_NOT_ELIGIBLE,
                        "detail": "already_served_by_other_receipt",
                        "status": it.get("status"),
                    }
                if it.get("status") != "queued":
                    return {
                        "applied": False,
                        "reason_code": RC_ESCALATION_SERVED_NOT_ELIGIBLE,
                        "status": it.get("status"),
                    }
                keys = (
                    "status", "served_at", "served_by",
                    "served_receipt_id", "served_evidence",
                )
                before = {k: it.get(k) for k in keys}
                it["status"] = ESCALATION_RESUME_SERVED_STATUS
                it["served_at"] = float(now)
                it["served_by"] = str(served_by or "reconciliation")[:64]
                it["served_receipt_id"] = ref[:128]
                it["served_evidence"] = str(served_evidence or "")[:512]
                it.pop("hold_reason", None)
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_ESCALATION_SERVED_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_ESCALATION_SERVED_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_ESCALATION_SERVED_MISSING}

    # ── V12-B6：接续凭据的账本锚定（签发事实可撤销/可核销）与人工重新申请 ──

    def record_continuation_claim(
        self, queue_id: str, *, claim_id: str, now: float
    ) -> dict[str, Any]:
        """把已签发凭据的 claim_id 锚定到接续项（派发瞬间；仅 claimed 状态可写）。

        锚定失败即调用方必须撤销该凭据并不启动 run（否则会出现无法追踪/无法撤销的
        活凭据）。同一 claim_id 重复写入幂等；不同 claim_id 覆盖前值（每次派发重新签发）。
        """

        cid = str(claim_id or "")
        if not cid:
            return {"applied": False, "reason_code": RC_CONTINUATION_CLAIM_INVALID}
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                if it.get("status") != "claimed":
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_CLAIM_STATE_CHANGED,
                        "status": it.get("status"),
                    }
                if str(it.get("handoff_claim_id") or "") == cid:
                    return {"applied": True, "item": self._public(it), "duplicate": True}
                before = {
                    key: it.get(key)
                    for key in ("handoff_claim_id", "handoff_claim_issued_at",
                                "handoff_claim_revoked_at", "handoff_claim_consumed_at")
                }
                it["handoff_claim_id"] = cid
                it["handoff_claim_issued_at"] = float(now)
                it.pop("handoff_claim_revoked_at", None)
                it.pop("handoff_claim_consumed_at", None)
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    def settle_continuation_claim(
        self, queue_id: str, *, claim_id: str, state: str, now: float
    ) -> dict[str, Any]:
        """标记凭据已撤销/已消费（幂等；claim_id 不匹配即拒绝，不跨凭据核销）。"""

        cid = str(claim_id or "")
        if state not in ("revoked", "consumed"):
            return {"applied": False, "reason_code": RC_CONTINUATION_CLAIM_INVALID}
        if not cid:
            return {"applied": False, "reason_code": RC_CONTINUATION_CLAIM_INVALID}
        field = "handoff_claim_revoked_at" if state == "revoked" else "handoff_claim_consumed_at"
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                if str(it.get("handoff_claim_id") or "") != cid:
                    return {"applied": False, "reason_code": RC_CONTINUATION_CLAIM_STATE_CHANGED}
                if it.get(field):
                    return {"applied": True, "item": self._public(it), "duplicate": True}
                before = it.get(field)
                it[field] = float(now)
                try:
                    self._save()
                except QueuePersistError as exc:
                    if before is None:
                        it.pop(field, None)
                    else:
                        it[field] = before
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    def request_continuation_recheck(
        self, queue_id: str, *, expected_handoff_id: str, now: float
    ) -> dict[str, Any]:
        """人工「重新申请」的唯一账本动作：仅把**终态 HOLD** 的接续项交回 bounded tick 重判。

        不新建接续项、不签发凭据、不结算、不重放、不启动 run；权威判据与签发仍在
        yield_continuation / D 侧 attach。幂等：同一 handoff 重复请求只改同一行，
        已处于待重判状态时 applied=True + already_requested=True。

        V12-C28 F1（D2-25 实测 q_b29242ed5fdd）：仅**终态 HOLD** 可首次申请；自然
        非终态 HOLD（有界重查窗口内）与已取消/claimed 一律拒绝（409）且**零写入**；
        幂等只认真实申请事实（hold_reason=recheck_requested + recheck_requested_at>0
        + recheck_request_count>=1），不再把 recheck_at<=now 当作已申请。
        """

        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != YIELD_CONTINUATION_ORIGIN:
                    continue
                raw_handoff = it.get("handoff")
                facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
                if str(facts.get("handoff_id") or "") != str(expected_handoff_id or ""):
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_FACTS_CHANGED,
                        "status": it.get("status"),
                    }
                if it.get("status") != HANDOFF_PENDING_STATUS:
                    # 已在派发/终态/已取消：不可重新申请（取消不复活；claimed 不可取消）。
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_RECHECK_NOT_ELIGIBLE,
                        "status": it.get("status"),
                    }
                keys = ("hold_reason", "held_at", "recheck_at", "handoff_hold_final",
                        "recheck_requested_at", "recheck_request_count")
                before = {k: it.get(k) for k in keys}
                # V12-C28 F1：幂等只认**真实已申请**的账本事实；仅凭 recheck_at<=now
                # （自然非终态 HOLD 的有界重查窗口）不得当作已申请。
                try:
                    requested_at = float(it.get("recheck_requested_at") or 0)
                except (TypeError, ValueError):
                    requested_at = 0.0
                try:
                    requested_count = int(it.get("recheck_request_count") or 0)
                except (TypeError, ValueError):
                    requested_count = 0
                already_requested = (
                    str(it.get("hold_reason") or "") == RC_CONTINUATION_RECHECK_REQUESTED
                    and requested_at > 0
                    and requested_count >= 1
                )
                if already_requested:
                    return {
                        "applied": True,
                        "item": self._public(it),
                        "already_requested": True,
                    }
                if not it.get("handoff_hold_final"):
                    # 自然非终态 HOLD：不可人工重新申请，零写入（不 pop、不写 recheck_at）。
                    return {
                        "applied": False,
                        "reason_code": RC_CONTINUATION_RECHECK_NOT_ELIGIBLE,
                        "status": it.get("status"),
                    }
                it.pop("handoff_hold_final", None)
                it["recheck_at"] = float(now)
                it["hold_reason"] = RC_CONTINUATION_RECHECK_REQUESTED
                it["recheck_requested_at"] = float(now)
                it["recheck_request_count"] = int(it.get("recheck_request_count") or 0) + 1
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_CONTINUATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_CONTINUATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_CONTINUATION_MISSING}

    # ── V12-B6：过载旧账本条目的观测化（绑定权威 handoff，永不可派发）──

    def mark_handoff_observation_only(
        self,
        queue_id: str,
        *,
        expected_facts_sha256: str,
        reason_code: str,
        now: float,
        bound_handoff_seq: Any = None,
        bound_idempotency_key: str = "",
    ) -> dict[str, Any]:
        """把过载账本条目标记为只读观测（可与权威 run.yield_handoff 绑定）。

        queued → 降级回非活跃 handoff_pending；claimed 保持原状态只打观测戳（在途 run
        不可回滚，但绝不再被领取/派发）；已是观测态则幂等返回。持久化失败 → 内存回滚。
        """

        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != queue_id or it.get("origin") != OVERLOAD_HANDOFF_ORIGIN:
                    continue
                raw_handoff = it.get("handoff")
                facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
                if handoff_facts_sha256(facts) != str(expected_facts_sha256 or ""):
                    return {"applied": False, "reason_code": RC_HANDOFF_FACTS_CHANGED}
                keys = (
                    "status", "hold_reason", "held_at", "claimed_at", "claimed_by",
                    "recheck_at", "handoff_hold_final", "handoff_admitted_at",
                    "handoff_observation_only", "handoff_bound_seq", "handoff_bound_key",
                    "handoff_observed_at",
                )
                before = {k: it.get(k) for k in keys}
                if it.get("status") == "queued":
                    self._demote_handoff_locked(it, str(reason_code or ""), now, final=True)
                else:
                    it["hold_reason"] = str(reason_code or "")
                    it["held_at"] = float(now)
                    it["handoff_hold_final"] = True
                    it.pop("recheck_at", None)
                it["handoff_observation_only"] = True
                it["handoff_observed_at"] = float(now)
                # 绑定字段每次按当前权威事实重写（None/"" = 清除过期绑定，不留旧值）。
                it["handoff_bound_seq"] = bound_handoff_seq
                it["handoff_bound_key"] = str(bound_idempotency_key or "")
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": (
                            RC_HANDOFF_OBSERVATION_PERSIST_UNCERTAIN
                            if uncertain
                            else RC_HANDOFF_OBSERVATION_NOT_COMMITTED
                        ),
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {"applied": True, "item": self._public(it)}
            return {"applied": False, "reason_code": RC_HANDOFF_OBSERVATION_MISSING}

    def dispatchable_overload_handoffs(self, session_id: str) -> list[dict[str, Any]]:
        """只读：本会话仍可派发的过载账本条目（queued/claimed 且未观测化）。"""

        with self._exclusive_locked():
            return [
                self._public(it)
                for it in self._items
                if it.get("session_id") == session_id
                and it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
                and it.get("status") in ("queued", "claimed")
                and not it.get("handoff_observation_only")
            ]

    # ── V12-P0-529-B3：普通直接发送（无 queue_id）事故入口的观察/建立/过期 ──

    def direct_observations(self) -> list[dict[str, Any]]:
        """待判据的直接发送观察项（非活跃；仅 bounded tick 读取）。"""
        with self._exclusive_locked():
            return [
                self._public(it)
                for it in self._items
                if it.get("origin") == OVERLOAD_DIRECT_ORIGIN
                and it.get("status") == DIRECT_OBSERVED_STATUS
            ]

    def record_direct_observation(
        self,
        *,
        session_id: str,
        baseline_seq: int,
        now: float,
        ingress_id: str = "",
        workspace_scope: str = "",
        workspace_epoch: int | None = None,
        model: Any = None,
        reasoning_effort: Any = None,
        reasoning_mode: str = "auto",
    ) -> dict[str, Any]:
        """原子登记一次直接发送的观察项（幂等；零 claim、零原消息）。

        baseline_seq 由服务端事件流 max_seq 提供（不是客户端值）；ingress_id 缺省时
        服务端生成。观察项不携带任何执行授权，也不进入 FIFO。
        """
        if not isinstance(session_id, str) or not session_id:
            return {"observed": False, "reason_code": RC_DIRECT_FACTS_INVALID, "detail": "session_id"}
        if not isinstance(baseline_seq, int) or isinstance(baseline_seq, bool) or baseline_seq < 0:
            return {"observed": False, "reason_code": RC_DIRECT_FACTS_INVALID, "detail": "baseline_seq"}
        op = str(ingress_id or f"obs_{uuid.uuid4().hex[:12]}")
        with self._exclusive_locked():
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == OVERLOAD_DIRECT_ORIGIN
                    and it.get("origin_operation_id") == op
                ):
                    return {
                        "observed": False,
                        "duplicate": True,
                        "reason_code": RC_DIRECT_DUPLICATE,
                        "queue_id": it.get("queue_id"),
                        "ingress_id": op,
                    }
            receipt = self._operation_receipts.get(
                self._operation_key(session_id, OVERLOAD_DIRECT_ORIGIN, op)
            )
            if receipt is not None:
                return {
                    "observed": False,
                    "duplicate": True,
                    "reason_code": RC_DIRECT_DUPLICATE,
                    "queue_id": receipt.get("queue_id"),
                    "ingress_id": op,
                }
            self._seq += 1
            item: dict[str, Any] = {
                "queue_id": f"q_{uuid.uuid4().hex[:12]}",
                "_seq": self._seq,
                "session_id": session_id,
                "message": "",  # 不存原消息：禁止重放
                "attachments": [],
                "attachment_facts": [],
                "model": model,
                "model_change": False,
                "reasoning_effort": reasoning_effort,
                "reasoning_mode": str(reasoning_mode or "auto"),
                "created_at": now,
                "status": DIRECT_OBSERVED_STATUS,
                "origin": OVERLOAD_DIRECT_ORIGIN,
                "origin_operation_id": op,
                "baseline_seq": int(baseline_seq),
            }
            if workspace_scope:
                item["workspace_scope"] = workspace_scope
            if workspace_epoch is not None:
                item["workspace_epoch"] = workspace_epoch
            self._items.append(item)
            try:
                self._save()
            except QueuePersistError as exc:
                self._items = [row for row in self._items if row is not item]
                self._seq -= 1
                uncertain = exc.stage == "commit_outcome_uncertain"
                return {
                    "observed": False,
                    "reason_code": RC_DIRECT_PERSIST_UNCERTAIN if uncertain else RC_DIRECT_NOT_COMMITTED,
                    "persist_uncertain": uncertain,
                    "detail": str(exc),
                }
            return {
                "observed": True,
                "duplicate": False,
                "reason_code": RC_DIRECT_OBSERVED,
                "queue_id": item["queue_id"],
                "ingress_id": op,
                "baseline_seq": int(baseline_seq),
                "observation_sha256": direct_observation_sha256(item),
            }

    def establish_direct_handoff(
        self,
        *,
        session_id: str,
        observation_queue_id: str,
        expected_observation_sha256: str,
        run_generation: str,
        reason: str,
        facts: dict[str, Any],
        message: str,
        now: float,
    ) -> dict[str, Any]:
        """原子：观察项 → 唯一 handoff_pending 交接项（幂等键 = direct:<run_generation>）。

        不伪造 claim：交接项无 claimed_at/claimed_by/accepted_run_generation；
        不重放原消息：message 恒为固定接续提示；观察项转终态 established（留痕可查）。
        模型按 facts["model"]（服务端 run.end 的 model_used）冻结，接续轮不得改模型。
        """
        if not _safe_reason_token(reason):
            return {
                "established": False,
                "reason_code": RC_DIRECT_FACTS_INVALID,
                "detail": "reason token invalid",
            }
        if not isinstance(run_generation, str) or not run_generation:
            return {"established": False, "reason_code": RC_DIRECT_FACTS_INVALID, "detail": "run_generation"}
        if not isinstance(facts, dict) or not facts.get("handoff_id"):
            return {"established": False, "reason_code": RC_DIRECT_FACTS_INVALID, "detail": "facts.handoff_id"}
        op = f"direct:{run_generation}"
        with self._exclusive_locked():
            for it in self._items:
                if (
                    it.get("session_id") == session_id
                    and it.get("origin") == OVERLOAD_HANDOFF_ORIGIN
                    and it.get("origin_operation_id") == op
                ):
                    existing = it.get("handoff")
                    return {
                        "established": False,
                        "duplicate": True,
                        "reason_code": RC_HANDOFF_DUPLICATE,
                        "queue_id": it.get("queue_id"),
                        "handoff_id": existing.get("handoff_id") if isinstance(existing, dict) else None,
                    }
            receipt = self._operation_receipts.get(
                self._operation_key(session_id, OVERLOAD_HANDOFF_ORIGIN, op)
            )
            if receipt is not None:
                return {
                    "established": False,
                    "duplicate": True,
                    "reason_code": RC_HANDOFF_DUPLICATE,
                    "queue_id": receipt.get("queue_id"),
                }
            obs = next(
                (
                    it
                    for it in self._items
                    if it.get("queue_id") == observation_queue_id
                    and it.get("session_id") == session_id
                    and it.get("origin") == OVERLOAD_DIRECT_ORIGIN
                ),
                None,
            )
            if obs is None:
                return {"established": False, "reason_code": RC_DIRECT_OBSERVATION_MISSING}
            if obs.get("status") != DIRECT_OBSERVED_STATUS:
                return {
                    "established": False,
                    "reason_code": RC_DIRECT_OBSERVATION_STATE,
                    "status": obs.get("status"),
                }
            if direct_observation_sha256(obs) != str(expected_observation_sha256):
                return {"established": False, "reason_code": RC_DIRECT_OBSERVATION_CHANGED}
            self._seq += 1
            item: dict[str, Any] = {
                "queue_id": f"q_{uuid.uuid4().hex[:12]}",
                "_seq": self._seq,
                "session_id": session_id,
                "message": message,  # 固定接续提示，非原消息
                "attachments": [],
                "attachment_facts": [],
                "model": facts.get("model"),
                "model_change": False,
                "reasoning_effort": obs.get("reasoning_effort"),
                "reasoning_mode": str(obs.get("reasoning_mode") or "auto"),
                "created_at": now,
                "status": HANDOFF_PENDING_STATUS,
                "origin": OVERLOAD_HANDOFF_ORIGIN,
                "origin_operation_id": op,
                "handoff": facts,
            }
            if obs.get("workspace_scope"):
                item["workspace_scope"] = obs["workspace_scope"]
            if obs.get("workspace_epoch") is not None:
                item["workspace_epoch"] = obs["workspace_epoch"]
            before = {k: obs.get(k) for k in ("status", "terminal_at", "handoff_id")}
            obs["status"] = "established"
            obs["terminal_at"] = now
            obs["handoff_id"] = str(facts.get("handoff_id") or "")
            self._items.append(item)
            try:
                self._save()
            except QueuePersistError as exc:
                self._items = [row for row in self._items if row is not item]
                self._seq -= 1
                for key, value in before.items():
                    if value is None:
                        obs.pop(key, None)
                    else:
                        obs[key] = value
                uncertain = exc.stage == "commit_outcome_uncertain"
                return {
                    "established": False,
                    "reason_code": RC_DIRECT_PERSIST_UNCERTAIN if uncertain else RC_DIRECT_NOT_COMMITTED,
                    "persist_uncertain": uncertain,
                    "detail": str(exc),
                }
            return {
                "established": True,
                "duplicate": False,
                "reason_code": RC_DIRECT_ESTABLISHED,
                "queue_id": item["queue_id"],
                "handoff_id": facts.get("handoff_id"),
                "next_at": facts.get("next_at"),
                "wait_s": facts.get("wait_s"),
                "handoff": facts,
            }

    def expire_direct_observation(
        self,
        observation_queue_id: str,
        *,
        expected_observation_sha256: str,
        reason_code: str,
        now: float,
    ) -> dict[str, Any]:
        """观察项转终态 expired（不产生交接项；原因留痕可查）。"""
        with self._exclusive_locked():
            for it in self._items:
                if it.get("queue_id") != observation_queue_id or it.get("origin") != OVERLOAD_DIRECT_ORIGIN:
                    continue
                if it.get("status") != DIRECT_OBSERVED_STATUS:
                    return {
                        "applied": False,
                        "reason_code": RC_DIRECT_OBSERVATION_STATE,
                        "status": it.get("status"),
                    }
                if direct_observation_sha256(it) != str(expected_observation_sha256):
                    return {"applied": False, "reason_code": RC_DIRECT_OBSERVATION_CHANGED}
                before = {k: it.get(k) for k in ("status", "terminal_at", "expire_reason")}
                it["status"] = "expired"
                it["terminal_at"] = now
                it["expire_reason"] = str(reason_code or "")
                try:
                    self._save()
                except QueuePersistError as exc:
                    for key, value in before.items():
                        if value is None:
                            it.pop(key, None)
                        else:
                            it[key] = value
                    uncertain = exc.stage == "commit_outcome_uncertain"
                    return {
                        "applied": False,
                        "reason_code": RC_DIRECT_PERSIST_UNCERTAIN if uncertain else RC_DIRECT_NOT_COMMITTED,
                        "persist_uncertain": uncertain,
                        "detail": str(exc),
                    }
                return {
                    "applied": True,
                    "reason_code": RC_DIRECT_EXPIRED,
                    "expire_reason": str(reason_code or ""),
                }
            return {"applied": False, "reason_code": RC_DIRECT_OBSERVATION_MISSING}

    def _demote_handoff_locked(self, head: dict[str, Any], reason_code: str, now: float, *, final: bool) -> None:
        """queued → handoff_pending（非活跃）：不派发、不阻塞 FIFO，等重新判据。"""
        head["status"] = HANDOFF_PENDING_STATUS
        head["hold_reason"] = reason_code
        head["held_at"] = now
        head.pop("claimed_at", None)
        head.pop("claimed_by", None)
        if final:
            head["handoff_hold_final"] = True
        else:
            head["recheck_at"] = now + HANDOFF_DEMOTE_RECHECK_S

    def _handoff_claim_gate_locked(self, head: dict[str, Any], now: float) -> bool:
        """True = 允许领取；False = 不可领取（未到期原样留队，或已降级回 pending）。"""
        if head.get("handoff_observation_only"):
            # V12-B6：观测态条目永不可领取（唯一可派发权威 = run.yield_handoff 接续项）。
            return False
        raw_handoff = head.get("handoff")
        facts: dict[str, Any] = raw_handoff if isinstance(raw_handoff, dict) else {}
        if not facts.get("handoff_id"):
            self._demote_handoff_locked(head, HOLD_FACTS_INVALID, now, final=True)
            return False
        raw_next_at = facts.get("next_at")
        if raw_next_at is None:
            self._demote_handoff_locked(head, HOLD_FACTS_INVALID, now, final=True)
            return False
        try:
            next_at = float(raw_next_at)
        except (TypeError, ValueError):
            self._demote_handoff_locked(head, HOLD_FACTS_INVALID, now, final=True)
            return False
        if now < next_at:
            return False  # 未到期：正常等待，不写 hold、不派发
        admitted_at = float(head.get("handoff_admitted_at") or 0)
        if not admitted_at or now - admitted_at > HANDOFF_ADMISSION_TTL_S:
            self._demote_handoff_locked(head, HOLD_ADMISSION_STALE, now, final=False)
            return False
        if int(head.get("handoff_start_attempts") or 0) >= HANDOFF_MAX_START_ATTEMPTS:
            self._demote_handoff_locked(head, HOLD_START_ATTEMPTS_EXHAUSTED, now, final=True)
            return False
        head["handoff_start_attempts"] = int(head.get("handoff_start_attempts") or 0) + 1
        return True

    def compact(self, keep_n: int = TERMINAL_HISTORY_KEEP_N) -> None:
        """终态条目滚动清理（保最近 keep_n 条终态历史）."""
        with self._exclusive_locked():
            if len(self._items) <= keep_n:
                return
            actives = [
                it
                for it in self._items
                if it.get("status") in (
                    "queued",
                    "claimed",
                    "interject_pending",
                    HANDOFF_PENDING_STATUS,
                    DIRECT_OBSERVED_STATUS,
                )
                or (it.get("registered_ci_wait") and not it.get("resumed_job_id") and not it.get("ci_wait_hold_reason")
                    and it.get("status") == "completed"
                    and _now() < float(it["registered_ci_wait"].get("expires_at") or 0) + 3600)
            ]
            terminals = [it for it in self._items if it not in actives]
            keep = terminals[-keep_n:] if keep_n > 0 else []
            for it in terminals[:len(terminals) - len(keep)]:
                origin, op = it.get("origin"), it.get("origin_operation_id")
                if not origin or not op:
                    continue
                key = self._operation_key(str(it.get("session_id") or ""), str(origin), str(op))
                # Compact receipt and removal commit in the same atomic queue write.
                self._operation_receipts.setdefault(key, {
                    "queue_id": it.get("queue_id"), "status": it.get("status"),
                    "workspace_scope": it.get("workspace_scope"),
                    "message_sha256": self._message_digest(str(it.get("message") or "")),
                    "compacted": True,
                    "run_reason": self._safe_run_reason(it),
                    "terminal_at": it.get("terminal_at"),
                })
            self._items = actives + keep
            self._save()

    # ── Phase3 M2（G2）：插话三口径时延聚合（只读，不产生写副作用）──

    @staticmethod
    def _pct(sorted_vals: list[float], p: float) -> float | None:
        """最近邻序法百分位（机械可复算；n=0 → None，不造数）."""
        if not sorted_vals:
            return None
        k = max(1, min(len(sorted_vals), int((p * len(sorted_vals) + 0.999999) // 1)))
        return sorted_vals[k - 1]

    def _interject_metric_rows(
        self, session_id: str | None
    ) -> tuple[list[dict[str, Any]], set[str]]:
        """构建插话终态样本行（单一实现；session_id=None 即跨 session 全量）.

        行结构与分桶口径被单 session / 全局两个视图共用（单一事实源）；
        返回 (rows, sessions)——sessions 为样本来源 session_id 集合（全局视图
        sessions_in_window 的事实源；单 session 视图忽略之）。
        """
        rows: list[dict[str, Any]] = []
        sessions: set[str] = set()
        with self._lock:
            items = [dict(it) for it in self._items]
        for it in items:
            if session_id is not None and it.get("session_id") != session_id:
                continue
            if it.get("status") != "interject_received":
                continue
            c = it.get("created_at")
            a = it.get("interject_requested_at")
            r = it.get("received_at")
            if not (c and a and r):
                continue
            row: dict[str, Any] = {
                "queue_id": it.get("queue_id"),
                "grade": self._public(it).get("grade"),
                "t_ack_ms": round((a - c) * 1000, 1),
                "t_persist_ms": round((r - a) * 1000, 1),
                "t_effect_ms": round((r - c) * 1000, 1),
                "t_applied_ms": (
                    round((it["applied_at"] - c) * 1000, 1) if it.get("applied_at") else None
                ),
            }
            # Phase4 M3 四桶机械归属（§7）：interruptible=本轮含打断回执；
            # 其余按消费点：final_gate→llm_stream；gap_harvest→idle；
            # round_start/无戳记（老数据）→natural_boundary（轮转消费缺省）。
            # Phase5 M2（设计 §2.2.3）：llm_stream_interrupt（流内插话打断收割）
            # 判序最前——先于 interrupt_receipt，防跨轮残值 True 劫持新桶样本
            # （该消费点 interrupt_receipt 恒 False，双保险）。
            # 可观测性 M1a（2026-10-14，G1 修复）：sync_window_poll（Phase6 M1
            # 同步窗口轮询收割，engine L2080/L2094 写入、receipt 恒 False）独立
            # 成桶——精确值 consumed_via 优先于布尔标记 interrupt_receipt，与
            # 上面同理；此前落 else 误归 natural_boundary，两桶同时失真
            # （docs/ANALYSIS-20261014-observability-m0-findings.md §3-G1）。
            if it.get("consumed_via") == "llm_stream_interrupt":
                bucket = "llm_stream_interrupt"
            elif it.get("consumed_via") == "sync_window_poll":
                bucket = "sync_window_poll"
            elif it.get("interrupt_receipt"):
                bucket = "interruptible"
            elif it.get("consumed_via") == "final_gate":
                bucket = "llm_stream"
            elif it.get("consumed_via") == "gap_harvest":
                bucket = "idle"
            else:
                bucket = "natural_boundary"
            row["bucket"] = bucket
            rows.append(row)
            sid = str(it.get("session_id") or "")
            if sid:
                sessions.add(sid)
        return rows, sessions

    def _interject_percentile_block(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in ("t_ack_ms", "t_persist_ms", "t_effect_ms", "t_applied_ms"):
            vals = sorted(row[key] for row in rows if row.get(key) is not None)
            out[f"p50_{key}"] = self._pct(vals, 0.50)
            out[f"p95_{key}"] = self._pct(vals, 0.95)
        return out

    # 可观测性 M1c 修订（2026-10-14，§9 结构性零落地）：两桶 n=0 的成因是
    # 部署拓扑使然而非采样不足——后端为口径单一来源，前端仅渲染。
    # - sync_window_poll：web 页面自动化通道已剥离退役（2026-10-14），
    #   本部署不存在此消费路径；
    # - llm_stream：当前拓扑（流式 provider + Phase5 流内检查点默认开）下
    #   final_gate 收割窗被检查点先占（实测竞速窗上界 <350ms），无样本为
    #   健康形态。该属性是拓扑推断而非物理定律：若检查点关闸/切非流式
    #   provider，final_gate 会重新收割样本（n>0 时前端照常显示统计，
    #   标注自然不出现）。
    STRUCTURAL_ZERO_BUCKETS: ClassVar[dict[str, str]] = {
        "sync_window_poll": (
            "同步窗口轮询通道已随 web 页面自动化通道退役（2026-10-14 剥离）；"
            "当前部署不存在此消费路径，无样本为预期形态"
        ),
        "llm_stream": (
            "当前拓扑（流式 provider + Phase5 流内检查点默认开）下 final_gate "
            "保守等待的竞速窗被检查点先占收割（实测上界 <350ms）；无样本为"
            "健康形态，非采样不足"
        ),
    }

    def _interject_bucket_block(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        # Phase4 M3 分桶汇总（§7 验收面）：每桶 n/p50/p95，样本不足 5 标注
        # insufficient_sample（诚实口径，不冒充达标）。
        buckets_out: dict[str, Any] = {}
        # Phase5 M2：汇总桶序追加 llm_stream_interrupt（打断收割路径，独立统计，
        # 与保守等待路径 llm_stream 分开，不互相冒充；合并视图另列总口径）。
        # 可观测性 M1a：追加 sync_window_poll（M0 评审 B7 六桶全列口径）。
        # M1c 修订：每桶追加 structural_zero/zero_reason（§9 结构性零口径）。
        for b in (
            "interruptible",
            "natural_boundary",
            "llm_stream",
            "llm_stream_interrupt",
            "sync_window_poll",
            "idle",
        ):
            effs = sorted(
                row["t_effect_ms"]
                for row in rows
                if row.get("bucket") == b and row.get("t_effect_ms") is not None
            )
            buckets_out[b] = {
                "n": len(effs),
                "p50_t_effect_ms": self._pct(effs, 0.50),
                "p95_t_effect_ms": self._pct(effs, 0.95),
                "insufficient_sample": len(effs) < 5,
                "structural_zero": b in self.STRUCTURAL_ZERO_BUCKETS,
                "zero_reason": self.STRUCTURAL_ZERO_BUCKETS.get(b),
            }
        return buckets_out

    def aggregate_interject_metrics(self, session_id: str) -> dict[str, Any]:
        """三口径时延（ms）+ P50/P95（Phase3 §7.1，端侧零改动）.

        口径（全部由已有时间戳机械推导，无墙钟注入）：
        - t_ack_ms    = interject_requested_at - created_at（入队→HTTP 受理）
        - t_persist_ms= received_at - interject_requested_at（受理→进入会话历史，
                        含轮边界等待与 session 写盘；即「回执≠生效」的差值本体）
        - t_effect_ms = received_at - created_at（入队→生效端到端）
        - t_applied_ms= applied_at - created_at（入队→首个动作；未 applied 无值）
        只统计 interject_received* 终态项；denied/requeued 不混入（口径含混即失真）。
        """
        rows, _sessions = self._interject_metric_rows(session_id)
        out: dict[str, Any] = {
            "session_id": session_id,
            "n": len(rows),
            "items": rows,
        }
        out.update(self._interject_percentile_block(rows))
        out["buckets"] = self._interject_bucket_block(rows)
        return out

    def aggregate_interject_metrics_global(self) -> dict[str, Any]:
        """可观测性 M1b（B1/B5）：跨 session 合并的全局聚合（只读，零写副作用）.

        - 桶口径/三口径/百分位与单 session 视图同一实现（_interject_metric_rows
          单一事实源）；不含逐条 items——合并视图不做 per-session 明细（B1 YAGNI，
          明细走既有单 session 端点）。
        - window_terminal_cap=TERMINAL_HISTORY_KEEP_N：compact 终态滚动上限即
          本视图天然数据窗口（最近 N 条终态，非全历史）；消费端须标注防误读（B5）。
        - n=0 → p50/p95=null、sessions_in_window=0，不造数（同单 session 口径）。
        """
        rows, sessions = self._interject_metric_rows(None)
        out: dict[str, Any] = {
            "scope": "global",
            "session_id": None,
            "n": len(rows),
            "sessions_in_window": len(sessions),
            "window_terminal_cap": TERMINAL_HISTORY_KEEP_N,
        }
        out.update(self._interject_percentile_block(rows))
        out["buckets"] = self._interject_bucket_block(rows)
        return out


def coordinator_claim_callback(queue: HumanTurnQueue, claim: dict[str, Any], before_start=None):
    """Compose existing accepted-boundary callback with trusted dispatch provenance."""
    if claim.get("origin") != "coordinator_light":
        return before_start

    def accepted(session):
        from llm_loop.core.run_context import (
            current_dispatch_binding,
            current_run_generation,
            current_session_id,
            current_workspace_root,
        )

        generation = current_run_generation.get()
        sid = current_session_id.get()
        scope = current_workspace_root.get()
        holder = current_dispatch_binding.get()
        if (holder is None or sid != claim.get("session_id") or not scope
                or not claim.get("workspace_scope")
                or not queue._same_workspace_scope(scope, str(claim["workspace_scope"]))):
            raise ValueError("coordinator Run context does not match claim")
        operation = queue.bind_claimed_run(claim, generation)
        from llm_loop.web.coordinator_ci import registration_callback

        holder[:] = [(sid, generation, operation, registration_callback(queue, claim, generation))]
        if before_start is not None:
            before_start(session)

    return accepted
