"""Background external-execution registry with durable mechanical lifecycle facts.

``execute_command(run_in_background=true)`` and ``dsh_task(background=true)`` keep a
process-local handle for low-latency output/termination, while EventStore records the
stable owner/workspace/lifecycle facts needed after a runtime restart.  A fresh runtime
may observe an orphaned execution but never reattach, kill, restart, or otherwise reclaim
it automatically.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import signal
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from llm_loop.core.external_execution import (
    EVENT_EXTERNAL_EXECUTION_LAUNCHED,
    ExternalExecutionJournal,
)
from llm_loop.core.run_context import current_run_generation
from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

_DEFAULT_MAX_CONCURRENT = 5

# L03/L04 重启/断连四类对账（只读判据，不授予任何执行权）。
_RECONCILE_OBSERVE = "still_running"
_RECONCILE_SETTLE = "completed_trusted"
_RECONCILE_CONTINUE = "not_executed"
_RECONCILE_HOLD = "unknown"
_DURABLE_JOB_ID = re.compile(r"job-[0-9a-f]{20}\Z")
_RECONCILE_RECOVERY = {
    _RECONCILE_OBSERVE: (
        "原任务仍在本进程执行：按原 job_id 观察（job_output/wait）；"
        "客户端或连接器超时不代表失败，不要重提。"
    ),
    _RECONCILE_SETTLE: "已有可信终态：按原 job_id 结算一次并进入下一阶段；不要重提、不要重放副作用。",
    _RECONCILE_CONTINUE: (
        "权威事件流中确无该 job 的 launch 事实（未执行）：由原授权方按原 operation 走受管入口接续；"
        "本接口不提交、不重放。"
    ),
    _RECONCILE_HOLD: (
        "结果未知：保持 HOLD，先按原 operation/job 对账（受管 Worker 是否仍持有、是否有可信终态）；"
        "不得凭 PID/PGID/日志/超时接管、杀死、重启或重放。"
    ),
}
_RECONCILE_NEXT_CHECK = {
    _RECONCILE_OBSERVE: "按原 job_id 继续查询；进程终态≠业务验收。",
    _RECONCILE_SETTLE: "无需再查；结算一次后进入下一阶段。",
    _RECONCILE_CONTINUE: "接续前由受管入口复核授权、预算与原 operation 身份。",
    _RECONCILE_HOLD: "下一次检查：权威回执或受管 Worker 状态；仍不可证明则保持 HOLD。",
}


class JobLimitExceeded(RuntimeError):  # noqa: N818 - public compatibility name
    """Active background execution limit reached."""


class JobDurabilityError(RuntimeError):  # noqa: N818 - explicit launch contract failure
    """A durable launch fact was required but could not be committed."""


@dataclass
class JobEntry:
    """One process-local background execution handle."""

    id: str
    command: str
    proc: Any = None
    output: list[str] = field(default_factory=list)
    done: bool = False
    exit_code: int | None = None
    killed: bool = False
    session_id: str = ""
    origin_run_generation: str = ""
    # SA-PR145-FINAL-ATOMIC-RESUME：创建时即绑定的派工 operation_id——resume-job
    # 精确关联核验凭据（代次相等≠关联；同 owner/scope/代次的无关联 Job 不可冒认）
    origin_operation_id: str = ""
    workspace_root: str = ""
    executor: str = ""
    durable: bool = False
    cancel_durable: bool = False
    terminal_durable: bool = False
    # 机械生命周期事实（何时注册/何时观察到退出），供 UI 计算运行时长；
    # killed 仅表示终止已请求，finished_at 仍以 watcher 观察到退出为准。
    started_at: float = 0.0
    finished_at: float = 0.0
    journal: ExternalExecutionJournal | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    completion_event: threading.Event = field(default_factory=threading.Event, repr=False)


class JobRegistry:
    """Process-local handles backed by an optional durable ExternalExecutionJournal."""

    _instance: JobRegistry | None = None

    def __init__(self, *, event_store: Any | None = None) -> None:
        self._jobs: dict[str, JobEntry] = {}
        self._terminal_order: list[str] = []
        # Recent terminal output remains queryable for convenience, but completed
        # process handles are not durable truth and must not accumulate forever.
        self._max_terminal_jobs = 128
        self._lock = threading.Lock()
        self._seq = 0
        self._creating = 0
        self._journal = ExternalExecutionJournal(event_store)
        self._notify_data_dir: Path | None = None
        self.max_concurrent = _DEFAULT_MAX_CONCURRENT

    @classmethod
    def instance(cls) -> JobRegistry:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def configure(
        self,
        *,
        event_store: Any | None,
        data_dir: str | Path | None = None,
        max_concurrent: int | None = None,
    ) -> None:
        """Bind durable execution facts and the resolved runtime data owner.

        This does not mutate existing process handles. Production has one shared store/path;
        tests/hot construction may explicitly rebind them. No process-env fallback is used.
        """
        self._journal = ExternalExecutionJournal(event_store)
        self._notify_data_dir = (
            Path(data_dir).expanduser().resolve() if data_dir is not None else None
        )
        if max_concurrent is not None:
            self.max_concurrent = max(1, int(max_concurrent))

    @property
    def durable_enabled(self) -> bool:
        return self._journal.enabled

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if not j.done and not j.killed)

    @staticmethod
    def _process_group(proc: Any) -> int:
        pid = int(getattr(proc, "pid", 0) or 0)
        if pid <= 0:
            return 0
        try:
            return int(os.getpgid(pid))
        except (ProcessLookupError, PermissionError, OSError):
            return 0

    def _new_job_id(self, *, durable: bool) -> str:
        if durable:
            return f"job-{uuid.uuid4().hex[:20]}"
        self._seq += 1
        return f"job-{self._seq}"

    def create(
        self,
        proc: Any,
        command: str,
        session_id: str = "",
        *,
        workspace_root: str = "",
        executor: str = "execute_command",
        origin_operation_id: str = "",
    ) -> str:
        """Register a live process only after any required durable launch fact commits."""
        with self._lock:
            active = sum(1 for j in self._jobs.values() if not j.done and not j.killed)
            if active + self._creating >= self.max_concurrent:
                raise JobLimitExceeded(
                    f"活跃后台任务数已达上限 {self.max_concurrent}"
                    "（可等待已有任务结束；若用户明确要求取消现有任务，再走取消授权路径；"
                    "或由运维调整 JOB_MAX_CONCURRENT）"
                )
            self._creating += 1
            requires_durable = self._journal.enabled and bool(session_id)
            job_id = self._new_job_id(durable=requires_durable)

        canonical_workspace = ""
        if workspace_root:
            try:
                canonical_workspace = str(Path(workspace_root).expanduser().resolve())
            except OSError:
                canonical_workspace = str(Path(workspace_root).expanduser())
        command_sha256 = hashlib.sha256(command.encode("utf-8", "replace")).hexdigest()
        pid = int(getattr(proc, "pid", 0) or 0)
        pgid = self._process_group(proc)

        origin_run_generation = str(current_run_generation.get() or "")
        launch = None
        try:
            if requires_durable:
                launch = self._journal.launched(
                    session_id=session_id,
                    job_id=job_id,
                    workspace_root=canonical_workspace,
                    executor=str(executor or "external"),
                    command_sha256=command_sha256,
                    origin_run_generation=origin_run_generation,
                    origin_operation_id=origin_operation_id,
                    pid=pid,
                    pgid=pgid,
                )
                if launch is None:
                    raise JobDurabilityError("external execution launch fact unavailable")

            entry = JobEntry(
                id=job_id,
                command=command,
                proc=proc,
                session_id=session_id,
                origin_run_generation=origin_run_generation,
                origin_operation_id=str(origin_operation_id or ""),
                workspace_root=canonical_workspace,
                executor=str(executor or "external"),
                durable=bool(launch and launch.durable),
                started_at=time.time(),
                journal=self._journal,
            )
            with self._lock:
                # UUID-backed durable ids make collision practically impossible. Legacy
                # ids are allocated under the same lock for process-local compatibility.
                if job_id in self._jobs:
                    raise JobDurabilityError(f"duplicate external execution id: {job_id}")
                self._jobs[job_id] = entry
            return job_id
        finally:
            with self._lock:
                self._creating = max(0, self._creating - 1)

    def get(self, job_id: str) -> JobEntry | None:
        with self._lock:
            return self._jobs.get(job_id)

    def active_for_session(self, session_id: str) -> tuple[JobEntry, ...]:
        if not session_id:
            return ()
        with self._lock:
            return tuple(
                j
                for j in self._jobs.values()
                if j.session_id == session_id and not j.done and not j.killed
            )

    def active_all(self) -> tuple[JobEntry, ...]:
        """本进程内全部在跑的后台执行（跨 session，按 started_at 稳定排序）.

        在飞判据与 ``active_for_session`` 同源（``not done and not killed``），
        避免两个视图对「在跑」给出不同答案。只读；跨进程/重启后的执行不在本
        视图内（durable 事实见 journal，本方法不推断存活）。
        """
        with self._lock:
            return tuple(
                sorted(
                    (j for j in self._jobs.values() if not j.done and not j.killed),
                    key=lambda j: (j.started_at, j.id),
                )
            )

    def snapshots_for_session(self, session_id: str) -> tuple[dict[str, object], ...]:
        """Return owner-scoped local jobs plus durable nonterminal orphan facts.

        Completed jobs remain visible while this runtime still has their local handle.
        After restart, only durable launched-without-terminal executions are surfaced;
        no liveness, reattach, or reclaim authority is inferred from PID/PGID facts.
        """
        if not session_id:
            return ()
        with self._lock:
            local_ids = [entry.id for entry in self._jobs.values() if entry.session_id == session_id]
        snapshots: list[dict[str, object]] = []
        seen: set[str] = set()
        for job_id in local_ids:
            item = self.snapshot(job_id, session_id=session_id, for_display=True)
            if item is not None:
                snapshots.append(item)
                seen.add(job_id)
        for state in self._journal.nonterminal(session_id, for_display=True):
            if state.job_id in seen:
                continue
            item = self.snapshot(state.job_id, session_id=session_id, for_display=True)
            if item is not None:
                snapshots.append(item)
        return tuple(snapshots)

    def snapshot(
        self, job_id: str, *, session_id: str = "", for_display: bool = False,
    ) -> dict[str, object] | None:
        """Return local facts or owner-scoped durable facts without fabricating liveness."""
        entry = self.get(job_id)
        if entry is not None:
            if session_id and entry.session_id and entry.session_id != session_id:
                return None
            with entry._lock:
                if entry.killed:
                    state = "killed"
                elif entry.done:
                    state = "completed" if entry.exit_code == 0 else "failed"
                else:
                    state = "running"
                output = list(entry.output)
                exit_code = entry.exit_code
                killed = entry.killed
                cancel_durable = entry.cancel_durable
                terminal_durable = entry.terminal_durable
            durable_state = (
                entry.journal.state(entry.session_id, job_id, for_display=for_display)
                if entry.durable and entry.session_id and entry.journal is not None
                else None
            )
            return {
                "job_id": job_id,
                "session_id": entry.session_id,
                "origin_run_generation": entry.origin_run_generation,
                "origin_operation_id": entry.origin_operation_id,
                "command_sha256": hashlib.sha256(entry.command.encode("utf-8", "replace")).hexdigest(),
                "workspace_root": entry.workspace_root,
                "executor": entry.executor,
                "state": state,
                "exit_code": exit_code,
                "killed": killed,
                "cancel_requested": bool(
                    cancel_durable or (durable_state and durable_state.cancel_requested)
                ),
                "local_handle": True,
                "durable": entry.durable,
                "state_durable": (entry.durable if state == "running" else terminal_durable),
                "auto_reclaim": False,
                "output": output,
                "command": entry.command,
                "started_at": (entry.started_at or None),
                "finished_at": (entry.finished_at or None),
            }

        if not session_id:
            return None
        durable = self._journal.state(session_id, job_id, for_display=for_display)
        if durable is None:
            return None
        # A launched record without a terminal fact is epistemically orphaned after
        # restart.  PID/PGID observations are not sufficient authority to signal it.
        state = "orphaned" if durable.state == "running" else durable.state
        return {
            "job_id": job_id,
            "session_id": durable.session_id,
            "origin_run_generation": durable.origin_run_generation,
            "origin_operation_id": durable.origin_operation_id,
            "command_sha256": durable.command_sha256,
            "workspace_root": durable.workspace_root,
            "executor": durable.executor,
            "state": state,
            "exit_code": durable.exit_code,
            "killed": durable.killed,
            "cancel_requested": durable.cancel_requested,
            "local_handle": False,
            "durable": True,
            "state_durable": True,
            "auto_reclaim": False,
            "output": [],
            "command": "",
        }

    def reconcile(self, job_id: str, *, session_id: str = "") -> dict[str, object]:
        """L03/L04 四类对账（纯只读）：按原 job_id 判定断连/重启后的真实状态。

        分类：still_running（观察原任务）/ completed_trusted（结算一次）/
        not_executed（受管接续，由原授权方决定）/ unknown（HOLD）。
        本方法不写账本、不提交、不接管、不杀死、不重启、不重放；任何不可读、损坏或
        不一致的事实一律 unknown。客户端/连接器超时不是失败事实，不参与判定。
        """
        job_id = str(job_id or "").strip()
        owner = str(session_id or "")
        result: dict[str, object] = {
            "job_id": job_id,
            "session_id": owner,
            "origin_run_generation": "",
            "current_run_generation": str(current_run_generation.get() or ""),
            "origin_operation_id": "",
            "workspace_root": "",
            "executor": "",
            "command_sha256": "",
            "classification": _RECONCILE_HOLD,
            "reason_code": "",
            "observed_state": "none",
            "exit_code": None,
            "killed": False,
            "cancel_requested": False,
            "local_handle": False,
            "durable": False,
            "state_durable": False,
            "auto_reclaim": False,
            "may_observe": False,
            "may_settle": False,
            "may_continue": False,
            "may_takeover": False,
            "may_kill": False,
            "may_restart": False,
            "may_replay": False,
            "settle_once_key": "",
            "client_timeout_is_failure": False,
            "recovery": "",
            "next_check": "",
        }

        def finish(classification: str, reason_code: str) -> dict[str, object]:
            result["classification"] = classification
            result["reason_code"] = reason_code
            result["recovery"] = _RECONCILE_RECOVERY[classification]
            result["next_check"] = _RECONCILE_NEXT_CHECK[classification]
            return result

        def is_launch(event: Any) -> bool:
            if str(getattr(event, "type", "")) != EVENT_EXTERNAL_EXECUTION_LAUNCHED:
                return False
            payload = dict(getattr(event, "payload", None) or {})
            return str(payload.get("job_id") or "") == job_id

        def authoritative_launches(store: Any) -> list[Any] | None:
            """Fresh canonical read of this job's launch facts; None without an authoritative reader."""
            matcher: Any = getattr(store, "read_matching", None)
            if callable(matcher):
                matched: Any = matcher(owner, is_launch)
                return list(matched)
            reader: Any = getattr(store, "read", None)
            if callable(reader):
                events: Any = reader(owner)
                return [event for event in events if is_launch(event)]
            return None

        if not job_id:
            return finish(_RECONCILE_HOLD, "job_id_required")

        entry = self.get(job_id)
        if entry is not None:
            if owner and entry.session_id and entry.session_id != owner:
                return finish(_RECONCILE_HOLD, "job_owner_mismatch")
            with entry._lock:
                done, killed, exit_code = entry.done, entry.killed, entry.exit_code
                terminal_durable = entry.terminal_durable
                cancel_durable = entry.cancel_durable
            result.update(
                session_id=entry.session_id,
                origin_run_generation=entry.origin_run_generation,
                origin_operation_id=entry.origin_operation_id,
                workspace_root=entry.workspace_root,
                executor=entry.executor,
                command_sha256=hashlib.sha256(
                    entry.command.encode("utf-8", "replace")
                ).hexdigest(),
                exit_code=exit_code,
                killed=killed,
                cancel_requested=bool(cancel_durable),
                local_handle=True,
                durable=entry.durable,
            )
            if done or killed:
                observed = "killed" if killed else ("completed" if exit_code == 0 else "failed")
                result.update(
                    observed_state=observed,
                    state_durable=bool(terminal_durable),
                    may_settle=True,
                    settle_once_key=job_id,
                )
                return finish(_RECONCILE_SETTLE, "local_terminal_observed")
            result.update(observed_state="running", state_durable=entry.durable, may_observe=True)
            return finish(_RECONCILE_OBSERVE, "local_handle_active")

        if not owner:
            return finish(_RECONCILE_HOLD, "session_required_for_durable_facts")
        try:
            durable = self._journal.state(owner, job_id)
        except (OSError, ValueError, RuntimeError):
            return finish(_RECONCILE_HOLD, "durable_read_failed")
        if durable is not None:
            result.update(
                origin_run_generation=durable.origin_run_generation,
                origin_operation_id=durable.origin_operation_id,
                workspace_root=durable.workspace_root,
                executor=durable.executor,
                command_sha256=durable.command_sha256,
                exit_code=durable.exit_code,
                killed=durable.killed,
                cancel_requested=durable.cancel_requested,
                durable=True,
                state_durable=True,
            )
            if durable.state == "running":
                # 无本地句柄且无可信终态：PID/PGID/日志/超时都不构成接管或重放依据。
                result["observed_state"] = "orphaned"
                return finish(_RECONCILE_HOLD, "orphaned_without_trusted_terminal")
            result["observed_state"] = durable.state
            if int(getattr(durable, "terminal_seq", 0) or 0) > 0:
                result.update(may_settle=True, settle_once_key=job_id)
                return finish(_RECONCILE_SETTLE, "durable_terminal_recorded")
            return finish(_RECONCILE_HOLD, "terminal_fact_without_sequence")

        store = self._journal.event_store
        try:
            available = bool(self._journal.enabled and store is not None and store.exists(owner))
        except (OSError, ValueError, RuntimeError):
            return finish(_RECONCILE_HOLD, "durable_read_failed")
        if not available:
            return finish(_RECONCILE_HOLD, "no_durable_facts_for_owner")
        if not _DURABLE_JOB_ID.fullmatch(job_id):
            # 进程内序号 id 重启后可被复用，"读不到" 不能证明未执行。
            return finish(_RECONCILE_HOLD, "non_durable_job_id_unverifiable")
        try:
            launches = authoritative_launches(store)
            skipped = int(getattr(store, "last_read_skipped", 0) or 0)
        except (OSError, ValueError, RuntimeError):
            return finish(_RECONCILE_HOLD, "durable_read_failed")
        if launches is None:
            return finish(_RECONCILE_HOLD, "durable_read_failed")
        if skipped > 0:
            # 损坏行被跳过：不能把"读不到 launch"当成未执行。
            return finish(_RECONCILE_HOLD, "durable_read_skipped_rows")
        if launches:
            return finish(_RECONCILE_HOLD, "durable_facts_inconsistent")
        result["may_continue"] = True
        return finish(_RECONCILE_CONTINUE, "no_launch_fact_in_owner_stream")

    def completion_event(self, job_id: str, *, session_id: str) -> threading.Event | None:
        """Local exit notification for an exact owned handle; never reattaches a PID."""
        entry = self.get(job_id)
        if entry is None or not session_id or entry.session_id != session_id:
            return None
        return entry.completion_event

    def start_readers(self, job_id: str) -> None:
        entry = self.get(job_id)
        if entry is None or entry.proc is None:
            return
        for stream, tag in ((entry.proc.stdout, "stdout"), (entry.proc.stderr, "stderr")):
            if stream is not None:
                threading.Thread(
                    target=self._read_stream,
                    args=(job_id, stream, tag),
                    daemon=True,
                    name=f"job-{job_id}-{tag}",
                ).start()
        threading.Thread(
            target=self._watch_completion,
            args=(job_id,),
            daemon=True,
            name=f"job-{job_id}-watch",
        ).start()

    def _read_stream(self, job_id: str, stream: Any, tag: str) -> None:
        entry = self.get(job_id)
        if entry is None:
            return
        # Popen pipes may be text or binary. At EOF a binary stream returns
        # b"", which never matches the text sentinel and used to spin forever.
        while line := stream.readline():
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            with entry._lock:
                entry.output.append(f"[{tag}] {line.rstrip()}")

    def _watch_completion(self, job_id: str) -> None:
        entry = self.get(job_id)
        if entry is None or entry.proc is None:
            return
        proc = entry.proc
        code = proc.wait()
        exit_code = int(code) if isinstance(code, int) else getattr(proc, "returncode", None)
        with entry._lock:
            killed = entry.killed
        # Publish the durable terminal fact before exposing local terminal state.  If
        # the event transport fails, local completion remains usable but a fresh
        # runtime will honestly retain orphaned/unknown state.
        terminal_durable = False
        if entry.durable and entry.session_id and entry.journal is not None:
            terminal_record = entry.journal.terminal(
                session_id=entry.session_id,
                job_id=job_id,
                exit_code=exit_code,
                killed=killed,
            )
            terminal_durable = terminal_record is not None and bool(terminal_record.terminal_seq)
        with entry._lock:
            entry.done = True
            entry.exit_code = exit_code
            entry.terminal_durable = terminal_durable
            if not entry.finished_at:
                entry.finished_at = time.time()
        entry.completion_event.set()
        self._notify_completion(job_id)
        self._retain_terminal_handle(job_id)

    def _retain_terminal_handle(self, job_id: str) -> None:
        """Keep only a bounded recent terminal-handle cache; active jobs are never evicted."""
        with self._lock:
            if job_id not in self._jobs:
                return
            with suppress(ValueError):
                self._terminal_order.remove(job_id)
            self._terminal_order.append(job_id)
            while len(self._terminal_order) > max(0, int(self._max_terminal_jobs)):
                victim = self._terminal_order.pop(0)
                entry = self._jobs.get(victim)
                if entry is None:
                    continue
                # Only completion watchers enter this order.  Re-check the mechanical
                # terminal flags so a future lifecycle change cannot evict live work.
                if entry.done or entry.killed:
                    self._jobs.pop(victim, None)

    @staticmethod
    def _signal_proc(proc: Any) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError, AttributeError):
            proc.terminate()

    def _terminate_entry(self, entry: JobEntry, *, reason: str) -> bool:
        with entry._lock:
            if entry.done or entry.killed or entry.proc is None:
                return False
        durable_cancel = False
        if entry.durable and entry.session_id and entry.journal is not None:
            record = entry.journal.cancel_requested(
                session_id=entry.session_id,
                job_id=entry.id,
                reason=reason,
            )
            durable_cancel = record is not None and record.cancel_requested
        # Local safety/resource cancellation proceeds even when the fact transport fails;
        # a fresh runtime will then honestly have no durable cancel_requested fact.
        self._signal_proc(entry.proc)
        with entry._lock:
            entry.killed = True
            entry.cancel_durable = durable_cancel
        return True

    def kill(
        self, job_id: str, *, requester_session_id: str = "", reason: str = "user_job_kill"
    ) -> tuple[bool, str]:
        entry = self.get(job_id)
        if entry is None:
            if requester_session_id:
                durable = self._journal.state(requester_session_id, job_id)
                if durable is not None:
                    if durable.state != "running":
                        return False, "任务已结束"
                    return False, "任务仅有durable orphan事实；本进程无句柄，auto_reclaim=false"
            return False, "任务不存在"
        if requester_session_id and entry.session_id and entry.session_id != requester_session_id:
            return False, "任务不属于当前会话"
        with entry._lock:
            if entry.done or entry.killed:
                return False, "任务已结束"
        if not self._terminate_entry(entry, reason=reason):
            return False, "任务已结束或本进程无句柄"
        return True, "SIGTERM 已发送"

    def abandon(
        self,
        job_id: str,
        *,
        requester_session_id: str = "",
        reason: str = "",
    ) -> tuple[bool, str]:
        """受权人工处置：把**仅剩 durable orphan 事实**的任务登记为 abandoned.

        ``abandoned`` 是"结果未知"的处置终态，**不是**进程结果：不写 completed/failed，
        不重连/kill/重启/重放。本进程仍持有句柄的任务一律拒绝（应走 wait/job_kill）。
        """
        job_id = str(job_id or "").strip()
        if not job_id:
            return False, "缺少 job_id"
        if not str(reason or "").strip():
            return False, "缺少人工处置依据 reason"
        entry = self.get(job_id)
        if entry is not None:
            if requester_session_id and entry.session_id and entry.session_id != requester_session_id:
                return False, "任务不属于当前会话"
            with entry._lock:
                if entry.done or entry.killed:
                    return False, "任务已结束"
            return False, "本进程仍持有句柄：请用 wait/job_kill，不走 abandoned 处置"
        if not requester_session_id:
            return False, "需要当前会话身份"
        durable = self._journal.state(requester_session_id, job_id)
        if durable is None:
            return False, "任务不存在或不属于当前会话"
        if durable.state != "running":
            return False, "任务已结束"
        recorded = self._journal.abandon(
            session_id=requester_session_id,
            job_id=job_id,
            reason=str(reason).strip(),
        )
        if recorded is None:
            return False, "abandoned 处置事实未能写入事件流"
        if str(recorded.state) != "abandoned":
            # journal 返回了未变更的既有状态（未写入本次 abandoned 事实）→ 不得报成功。
            return False, "abandoned 处置事实未落盘，状态未变更"
        return True, "已登记 abandoned（人工处置：结果未知，不宣称完成/失败）"

    def cancel_session(self, session_id: str, *, run_generation: str = "") -> int:
        """Cancel local jobs owned by the exact session/run generation when supplied."""
        entries = self.active_for_session(session_id)
        target_generation = str(run_generation or "")
        count = 0
        for entry in entries:
            if target_generation and entry.origin_run_generation != target_generation:
                continue
            if self._terminate_entry(entry, reason="session_cancel"):
                count += 1
        return count

    def _notify_completion(self, job_id: str) -> None:
        try:
            entry = self.get(job_id)
            if entry is None:
                return
            with entry._lock:
                done, killed, exit_code = entry.done, entry.killed, entry.exit_code
            if killed:
                status, detail = "killed", "（已终止）"
            elif done and exit_code == 0:
                status, detail = "completed", "（exit=0）"
            elif done:
                status, detail = "failed", f"（exit={exit_code}）"
            else:
                return
            if self._notify_data_dir is None:
                logger.debug("job 终态通知未绑定 data_dir，跳过文件通知: job_id=%s", job_id)
                return
            base = self._notify_data_dir / "interop" / "lfl_to_dsh" / "pending"
            base.mkdir(parents=True, exist_ok=True)
            now = system_local_now()
            ts = now.strftime("%Y%m%d-%H%M%S")
            fname = f"{now.strftime('%Y%m%d')}-job-{ts}-{job_id}.json"
            payload = {
                "id": f"{now.strftime('%Y%m%d')}-job-{job_id}",
                "from": "job-registry",
                "to": "lfl",
                "ts": now.isoformat(),
                "topic": "notify",
                "ref": job_id,
                "body": f"[任务完成] job_id={job_id} 状态={status}{detail}",
                "status": "pending",
            }
            target = base / fname
            # 原子落盘：读方随时 glob pending/*.json；write_text 先创建空文件再写内容，
            # 读方会读到 0 字节（2026-12-21 CI test_watcher_notifies_killed
            # JSONDecodeError）。tmp + os.replace 保证可见的 .json 总是完整内容。
            tmp = base / f".{fname}.{uuid.uuid4().hex[:8]}.tmp"
            # 0o666 经 umask 收敛，保持与 write_text 相同的 inbox 文件权限语义。
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write(json.dumps(payload, ensure_ascii=False))
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            logger.info("job 终态通知已写入 inbox: job_id=%s status=%s", job_id, status)
        except Exception:  # noqa: BLE001 - notification is best-effort observability
            logger.warning("job 终态通知写入失败（fail-open）: job_id=%s", job_id, exc_info=True)


_ACTIVE_JOB_STATES = ("running", "orphaned")
_MAX_ACTIVE_JOB_LINES = 8
_MAX_TERMINAL_JOB_LINES = 3


def format_session_jobs_facts(session_id: str, *, registry: JobRegistry | None = None) -> str:
    """Mechanical wake-time projection of session-owned background jobs.

    EVO-20260919-eee9d3b8（人工已审）: schedule wake continuations historically started
    without the final receipts of jobs the same session launched before sleeping, which
    led to blind re-polling and replaying already-finished steps.  This helper projects
    registry facts only — no liveness inference, no advice, no cross-session data.
    Output is bounded (active first, then the most recent terminal entries).
    """
    if not session_id:
        return ""
    reg = registry if registry is not None else JobRegistry.instance()
    try:
        snapshots = reg.snapshots_for_session(session_id)
    except Exception:  # noqa: BLE001 — projection is fail-open observability
        return ""
    if not snapshots:
        return ""

    active: list[dict[str, object]] = []
    terminal: list[dict[str, object]] = []
    for snap in snapshots:
        (active if str(snap.get("state", "")) in _ACTIVE_JOB_STATES else terminal).append(snap)

    def _cmd_head(snap: dict[str, object]) -> str:
        raw = str(snap.get("command", "") or "").strip().replace("\n", " ")
        return raw[:60]

    def _output_tail(snap: dict[str, object]) -> str:
        raw_output = snap.get("output")
        entries = raw_output if isinstance(raw_output, list) else []
        lines = [str(line) for line in entries if str(line).strip()]
        return lines[-1].strip()[:80] if lines else ""

    lines: list[str] = []
    for snap in active[:_MAX_ACTIVE_JOB_LINES]:
        lines.append(
            f"{snap.get('job_id')} state={snap.get('state')}"
            f" executor={snap.get('executor')} cmd_head={_cmd_head(snap)}"
        )
    for snap in terminal[-_MAX_TERMINAL_JOB_LINES:]:
        exit_code = snap.get("exit_code")
        extra = f" exit={exit_code}" if exit_code is not None else ""
        tail = _output_tail(snap)
        tail_part = f" output_tail={tail}" if tail else ""
        lines.append(
            f"{snap.get('job_id')} state={snap.get('state')}{extra}"
            f" executor={snap.get('executor')}{tail_part}"
        )
    if not lines:
        return ""
    skipped_active = max(0, len(active) - _MAX_ACTIVE_JOB_LINES)
    skipped_terminal = max(0, len(terminal) - _MAX_TERMINAL_JOB_LINES)
    summary = (
        f"registry={len(snapshots)} active={len(active)} terminal={len(terminal)}"
        f"（active 列 {min(len(active), _MAX_ACTIVE_JOB_LINES)} 条"
        + (f"，省略 {skipped_active}" if skipped_active else "")
        + f"；terminal 列最近 {min(len(terminal), _MAX_TERMINAL_JOB_LINES)} 条"
        + (f"，省略 {skipped_terminal}" if skipped_terminal else "")
        + "）"
    )
    body = "\n".join(f"[程序投影·后台任务现状] {line}" for line in lines)
    return (
        "[程序投影·后台任务现状（机械事实·非建议·核验用 job_output）]\n"
        + body
        + f"\n[程序投影·后台任务现状] {summary}"
    )


__all__ = [
    "JobDurabilityError",
    "JobEntry",
    "JobLimitExceeded",
    "JobRegistry",
    "format_session_jobs_facts",
]
