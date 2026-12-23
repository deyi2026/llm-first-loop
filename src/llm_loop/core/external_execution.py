"""Durable mechanical facts for long-lived external executions.

This journal records ownership/lifecycle facts only.  It never decides whether an
execution is useful, whether its effects satisfy a task, or whether an orphan should
be reclaimed/restarted.  EventStore remains the append-only source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from llm_loop.event_log.model import (
    EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED,
    EVENT_EXTERNAL_EXECUTION_LAUNCHED,
    EVENT_EXTERNAL_EXECUTION_TERMINAL,
)


@dataclass(frozen=True)
class ExternalExecutionState:
    job_id: str
    session_id: str
    origin_run_generation: str
    workspace_root: str
    executor: str
    command_sha256: str
    pid: int
    pgid: int
    state: str
    exit_code: int | None = None
    killed: bool = False
    cancel_requested: bool = False
    cancel_reason: str = ""
    launch_seq: int = 0
    terminal_seq: int = 0
    cancel_seq: int = 0
    durable: bool = True
    origin_operation_id: str = ""


class ExternalExecutionJournal:
    """Append/read session-scoped external-execution lifecycle facts."""

    def __init__(self, event_store: Any | None) -> None:
        self.event_store = event_store

    @property
    def enabled(self) -> bool:
        store = self.event_store
        return store is not None and bool(getattr(store, "enabled", False))

    def _append(self, session_id: str, event_type: str, payload: dict[str, object]) -> Any | None:
        store = self.event_store
        if not self.enabled or store is None:
            return None
        return store.append(session_id, event_type, payload)

    def launched(
        self,
        *,
        session_id: str,
        job_id: str,
        workspace_root: str,
        executor: str,
        command_sha256: str,
        origin_run_generation: str = "",
        origin_operation_id: str = "",
        pid: int = 0,
        pgid: int = 0,
    ) -> ExternalExecutionState | None:
        """Persist launch ownership before a background-start receipt may be returned."""
        if not self.enabled:
            return ExternalExecutionState(
                job_id=job_id,
                session_id=session_id,
                origin_run_generation=str(origin_run_generation or ""),
                origin_operation_id=str(origin_operation_id or ""),
                workspace_root=workspace_root,
                executor=executor,
                command_sha256=command_sha256,
                pid=int(pid or 0),
                pgid=int(pgid or 0),
                state="running",
                durable=False,
            )
        existing = self.state(session_id, job_id)
        if existing is not None:
            if (
                existing.workspace_root == workspace_root
                and existing.origin_run_generation == str(origin_run_generation or "")
                and existing.origin_operation_id == str(origin_operation_id or "")
                and existing.executor == executor
                and existing.command_sha256 == command_sha256
            ):
                return existing
            return None
        event = self._append(
            session_id,
            EVENT_EXTERNAL_EXECUTION_LAUNCHED,
            {
                "job_id": job_id,
                "origin_run_generation": str(origin_run_generation or ""),
                "origin_operation_id": str(origin_operation_id or ""),
                "workspace_root": workspace_root,
                "executor": executor,
                "command_sha256": command_sha256,
                "pid": int(pid or 0),
                "pgid": int(pgid or 0),
                "auto_reclaim": False,
            },
        )
        if event is None:
            return None
        return ExternalExecutionState(
            job_id=job_id,
            session_id=session_id,
            origin_run_generation=str(origin_run_generation or ""),
            origin_operation_id=str(origin_operation_id or ""),
            workspace_root=workspace_root,
            executor=executor,
            command_sha256=command_sha256,
            pid=int(pid or 0),
            pgid=int(pgid or 0),
            state="running",
            launch_seq=int(getattr(event, "seq", 0) or 0),
        )

    def cancel_requested(
        self, *, session_id: str, job_id: str, reason: str
    ) -> ExternalExecutionState | None:
        state = self.state(session_id, job_id)
        if state is None:
            return None
        if not self.enabled:
            return state
        if state.cancel_requested:
            return state
        event = self._append(
            session_id,
            EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED,
            {
                "job_id": job_id,
                "reason": str(reason or "session_cancel"),
                "auto_reclaim": False,
            },
        )
        if event is None:
            return None
        return ExternalExecutionState(
            **{
                **state.__dict__,
                "cancel_requested": True,
                "cancel_reason": str(reason or "session_cancel"),
                "cancel_seq": int(getattr(event, "seq", 0) or 0),
            }
        )

    def terminal(
        self,
        *,
        session_id: str,
        job_id: str,
        exit_code: int | None,
        killed: bool,
    ) -> ExternalExecutionState | None:
        state = self.state(session_id, job_id)
        if state is None:
            return None
        if not self.enabled:
            return state
        if state.terminal_seq:
            return state
        normalized_exit = int(exit_code) if isinstance(exit_code, int) else None
        terminal_state = "killed" if killed else ("completed" if normalized_exit == 0 else "failed")
        event = self._append(
            session_id,
            EVENT_EXTERNAL_EXECUTION_TERMINAL,
            {
                "job_id": job_id,
                "state": terminal_state,
                "exit_code": normalized_exit,
                "killed": bool(killed),
                "auto_reclaim": False,
            },
        )
        if event is None:
            return None
        return ExternalExecutionState(
            **{
                **state.__dict__,
                "state": terminal_state,
                "exit_code": normalized_exit,
                "killed": bool(killed),
                "terminal_seq": int(getattr(event, "seq", 0) or 0),
            }
        )

    def abandon(
        self,
        *,
        session_id: str,
        job_id: str,
        reason: str,
        disposition: str = "human_abandoned_result_unknown",
    ) -> ExternalExecutionState | None:
        """Record an authorized human disposition for an orphaned execution.

        ``abandoned`` is a terminal *disposition* fact, not a process outcome: it
        never claims completed/failed (exit_code=None, killed=False).  Only
        orphaned (launched-without-terminal, no local handle) jobs are eligible;
        ``JobRegistry.abandon`` enforces the no-local-handle precondition.

        Returns the recorded ``abandoned`` state only when this call appended a
        new terminal event; returns ``None`` otherwise (journal disabled,
        unknown job, already terminal, or append failed).  Never hand back an
        unchanged state, so callers cannot mistake "nothing written" for success.
        """
        state = self.state(session_id, job_id)
        if state is None:
            return None
        if not self.enabled:
            # 不能写事件流时不得把未变更的 state 当成"已写入 abandoned"返回。
            return None
        if state.terminal_seq:
            # 已有终态（含先前 abandon/terminal）：不重复写第二条 terminal 事实，
            # 也不返回未变更的 state 让调用方误以为本次 abandon 生效。
            return None
        event = self._append(
            session_id,
            EVENT_EXTERNAL_EXECUTION_TERMINAL,
            {
                "job_id": job_id,
                "state": "abandoned",
                "exit_code": None,
                "killed": False,
                "auto_reclaim": False,
                "disposition": str(disposition or "human_abandoned_result_unknown"),
                "reason": str(reason or ""),
            },
        )
        if event is None:
            return None
        return ExternalExecutionState(
            **{
                **state.__dict__,
                "state": "abandoned",
                "exit_code": None,
                "killed": False,
                "terminal_seq": int(getattr(event, "seq", 0) or 0),
            }
        )

    def _events(self, session_id: str, *, for_display: bool) -> list[Any]:
        store = self.event_store
        if store is None:
            return []
        if for_display:
            reader = getattr(store, "read_external_execution_events_for_display", None)
            if callable(reader):
                return cast(list[Any], reader(session_id) or [])
        return getattr(store, "read_cached", store.read)(session_id) or []

    def nonterminal(
        self, session_id: str, *, for_display: bool = False,
    ) -> tuple[ExternalExecutionState, ...]:
        """List durable launched-without-terminal executions for one exact owner session."""
        store = self.event_store
        if not self.enabled or store is None or not session_id or not store.exists(session_id):
            return ()
        launched: dict[str, Any] = {}
        cancelled: dict[str, Any] = {}
        terminal_ids: set[str] = set()
        order: list[str] = []
        for event in self._events(session_id, for_display=for_display):
            payload = dict(getattr(event, "payload", None) or {})
            job_id = str(payload.get("job_id") or "")
            if not job_id:
                continue
            etype = str(getattr(event, "type", ""))
            if etype == EVENT_EXTERNAL_EXECUTION_LAUNCHED and job_id not in launched:
                launched[job_id] = event
                order.append(job_id)
            elif etype == EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED:
                cancelled[job_id] = event
            elif etype == EVENT_EXTERNAL_EXECUTION_TERMINAL:
                terminal_ids.add(job_id)

        states: list[ExternalExecutionState] = []
        for job_id in order:
            if job_id in terminal_ids:
                continue
            launch = launched[job_id]
            cancel = cancelled.get(job_id)
            lp = dict(getattr(launch, "payload", None) or {})
            cp = dict(getattr(cancel, "payload", None) or {}) if cancel is not None else {}
            states.append(
                ExternalExecutionState(
                    job_id=job_id,
                    session_id=session_id,
                    origin_run_generation=str(lp.get("origin_run_generation") or ""),
                    origin_operation_id=str(lp.get("origin_operation_id") or ""),
                    workspace_root=str(lp.get("workspace_root") or ""),
                    executor=str(lp.get("executor") or ""),
                    command_sha256=str(lp.get("command_sha256") or ""),
                    pid=int(lp.get("pid") or 0),
                    pgid=int(lp.get("pgid") or 0),
                    state="running",
                    cancel_requested=cancel is not None,
                    cancel_reason=str(cp.get("reason") or ""),
                    launch_seq=int(getattr(launch, "seq", 0) or 0),
                    cancel_seq=int(getattr(cancel, "seq", 0) or 0) if cancel is not None else 0,
                )
            )
        return tuple(states)

    def state(
        self, session_id: str, job_id: str, *, for_display: bool = False,
    ) -> ExternalExecutionState | None:
        """Rebuild one job from the owner's append-only event stream."""
        store = self.event_store
        if not self.enabled or store is None or not session_id or not store.exists(session_id):
            return None
        launch: Any | None = None
        terminal: Any | None = None
        cancel: Any | None = None
        for event in self._events(session_id, for_display=for_display):
            payload = dict(getattr(event, "payload", None) or {})
            if str(payload.get("job_id") or "") != job_id:
                continue
            etype = str(getattr(event, "type", ""))
            if etype == EVENT_EXTERNAL_EXECUTION_LAUNCHED and launch is None:
                launch = event
            elif etype == EVENT_EXTERNAL_EXECUTION_CANCEL_REQUESTED:
                cancel = event
            elif etype == EVENT_EXTERNAL_EXECUTION_TERMINAL:
                terminal = event
        if launch is None:
            return None
        lp = dict(getattr(launch, "payload", None) or {})
        cp = dict(getattr(cancel, "payload", None) or {}) if cancel is not None else {}
        tp = dict(getattr(terminal, "payload", None) or {}) if terminal is not None else {}
        terminal_state = str(tp.get("state") or "")
        state = terminal_state or "running"
        raw_exit = tp.get("exit_code")
        exit_code = int(raw_exit) if isinstance(raw_exit, int) else None
        return ExternalExecutionState(
            job_id=job_id,
            session_id=session_id,
            origin_run_generation=str(lp.get("origin_run_generation") or ""),
            origin_operation_id=str(lp.get("origin_operation_id") or ""),
            workspace_root=str(lp.get("workspace_root") or ""),
            executor=str(lp.get("executor") or ""),
            command_sha256=str(lp.get("command_sha256") or ""),
            pid=int(lp.get("pid") or 0),
            pgid=int(lp.get("pgid") or 0),
            state=state,
            exit_code=exit_code,
            killed=bool(tp.get("killed")),
            cancel_requested=cancel is not None,
            cancel_reason=str(cp.get("reason") or ""),
            launch_seq=int(getattr(launch, "seq", 0) or 0),
            terminal_seq=int(getattr(terminal, "seq", 0) or 0) if terminal is not None else 0,
            cancel_seq=int(getattr(cancel, "seq", 0) or 0) if cancel is not None else 0,
        )


__all__ = ["ExternalExecutionJournal", "ExternalExecutionState"]
