"""User-issued, bounded, revocable Autonomous Mandate for one Goal.

A mandate is the only authority that lets the program start follow-up runs for an
unfinished Goal without a new human message. It is minted only inside a genuine
human run (non-delegated ingress), bound to session + goal + goal generation,
bounded by run count / per-run round budget / expiry / no-progress fuse, and
revocable. It never mints an IngressToken and never interprets task semantics.

Authority boundary: this module stores and verifies mechanical facts only. It does
not decide what "unfinished" means semantically, does not summarize work, and does
not start any run. Every read path is fail-closed: an unreadable or tampered
ledger yields no mandate.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = "lfl.autonomy_mandate/v1"
LEDGER_NAME = "autonomy_mandates.jsonl"
KEY_NAME = "autonomy_mandates.key"
HEAD_NAME = "autonomy_mandates.head"
LOCK_NAME = "autonomy_mandates.lock"

MAX_RUNS_HARD = 200
MAX_ROUNDS_PER_RUN_HARD = 500
MAX_EXPIRY_DAYS = 90.0
DEFAULT_MAX_RUNS = 20
DEFAULT_MAX_ROUNDS_PER_RUN = 200
DEFAULT_EXPIRY_DAYS = 30.0
NO_PROGRESS_LIMIT = 2
CONSUMED_KEY_LIMIT = 64

STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"
STATUS_STALLED = "stalled"
STATUS_COMPLETED = "completed"
STATUS_EXPIRED = "expired"
STATUS_EXHAUSTED = "exhausted"

_GENESIS = "genesis"


class AutonomyLedgerError(RuntimeError):
    """The mandate ledger is unreadable, truncated or tampered; no mandate is usable."""


def _canonical(record: dict[str, Any]) -> bytes:
    content = {name: value for name, value in record.items() if name != "signature"}
    return json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _sign(record: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, _canonical(record), hashlib.sha256).hexdigest()


def _line_sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def effective_status(record: dict[str, Any], *, now: float | None = None) -> str:
    """Derive expiry/exhaustion from persisted facts; persisted terminal states win."""

    ts = float(now if now is not None else time.time())
    status = str(record.get("status") or "")
    if status != STATUS_ACTIVE:
        return status
    if float(record.get("expires_at") or 0.0) and ts > float(record.get("expires_at") or 0.0):
        return STATUS_EXPIRED
    if int(record.get("runs_used") or 0) >= int(record.get("max_runs") or 0):
        return STATUS_EXHAUSTED
    if int(record.get("no_progress_streak") or 0) >= int(record.get("no_progress_limit") or 0):
        return STATUS_STALLED
    return STATUS_ACTIVE


class AutonomyMandateStore:
    """Append-only, HMAC-chained mandate ledger under ``<audit_dir>``."""

    def __init__(self, audit_dir: str | Path) -> None:
        self._dir = Path(audit_dir)
        self._path = self._dir / LEDGER_NAME
        self._key_path = self._dir / KEY_NAME
        self._head_path = self._dir / HEAD_NAME
        self._lock_path = self._dir / LOCK_NAME
        self._lock = threading.RLock()

    # ── 低层：锁 / 密钥 / 读写 ──────────────────────────────────────────────

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self._dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            import fcntl

            fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "a") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _key(self, *, create: bool = False) -> bytes:
        if create:
            try:
                fd = os.open(self._key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(secrets.token_bytes(32))
                    handle.flush()
                    os.fsync(handle.fileno())
        try:
            info = self._key_path.lstat()
        except FileNotFoundError as exc:
            raise AutonomyLedgerError("autonomy mandate key is missing") from exc
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise AutonomyLedgerError("autonomy mandate key must be a private regular file")
        value = self._key_path.read_bytes()
        if len(value) != 32:
            raise AutonomyLedgerError("autonomy mandate key is invalid")
        return value

    def _read_lines(self) -> list[str]:
        if not self._path.exists():
            return []
        raw = self._path.read_text(encoding="utf-8")
        return [line for line in raw.splitlines() if line.strip()]

    def _absent(self) -> bool:
        """No ledger and no key yet: nothing was ever issued (not an error)."""

        return not self._path.exists() and not self._key_path.exists()

    def _head(self) -> dict[str, Any]:
        if not self._head_path.exists():
            return {"seq": 0, "sha256": _GENESIS}
        try:
            data = json.loads(self._head_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AutonomyLedgerError("autonomy mandate head is unreadable") from exc
        if not isinstance(data, dict):
            raise AutonomyLedgerError("autonomy mandate head is invalid")
        return data

    def _load(self, key: bytes) -> tuple[dict[str, dict[str, Any]], int, str]:
        """Fold verified lines into the last record per mandate; any defect fails closed."""

        lines = self._read_lines()
        prev = _GENESIS
        records: dict[str, dict[str, Any]] = {}
        for index, raw in enumerate(lines, start=1):
            try:
                record = json.loads(raw)
            except ValueError as exc:
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} is corrupt") from exc
            if not isinstance(record, dict) or record.get("schema") != SCHEMA:
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} has unknown schema")
            if int(record.get("seq") or 0) != index:
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} is out of sequence")
            if str(record.get("prev_sha256") or "") != prev:
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} breaks the hash chain")
            if not hmac.compare_digest(str(record.get("signature") or ""), _sign(record, key)):
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} signature mismatch")
            mandate_id = str(record.get("mandate_id") or "")
            if not mandate_id:
                raise AutonomyLedgerError(f"autonomy mandate ledger row {index} has no mandate_id")
            records[mandate_id] = record
            prev = _line_sha256(raw)
        head = self._head()
        if int(head.get("seq") or 0) != len(lines) or str(head.get("sha256") or "") != prev:
            raise AutonomyLedgerError("autonomy mandate ledger head mismatch (truncated or rewritten)")
        return records, len(lines), prev

    def _append(self, record: dict[str, Any], *, seq: int, prev: str, key: bytes) -> dict[str, Any]:
        record = dict(record)
        record["schema"] = SCHEMA
        record["seq"] = seq
        record["prev_sha256"] = prev
        record["signature"] = _sign(record, key)
        raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fd = os.open(self._path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(raw + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        temp = self._head_path.with_name(self._head_path.name + "." + secrets.token_hex(6) + ".tmp")
        try:
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"seq": seq, "sha256": _line_sha256(raw)}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self._head_path)
            dir_fd = os.open(self._dir, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            temp.unlink(missing_ok=True)
        return record

    # ── 公共面 ──────────────────────────────────────────────────────────────

    def issue(
        self,
        *,
        session_id: str,
        goal_id: str,
        goal_generation: str,
        issuer: dict[str, Any],
        max_runs: int = DEFAULT_MAX_RUNS,
        max_rounds_per_run: int = DEFAULT_MAX_ROUNDS_PER_RUN,
        expires_in_days: float = DEFAULT_EXPIRY_DAYS,
        no_progress_limit: int = NO_PROGRESS_LIMIT,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Mint one mandate. The caller must already have proven a human ingress."""

        sid = str(session_id or "").strip()
        gid = str(goal_id or "").strip()
        if not sid or not gid:
            raise ValueError("autonomy mandate requires session_id and goal_id")
        if not isinstance(issuer, dict) or issuer.get("human") is not True:
            raise ValueError("autonomy mandate requires a verified human issuer")
        runs = int(max_runs)
        rounds = int(max_rounds_per_run)
        days = float(expires_in_days)
        if runs < 1 or runs > MAX_RUNS_HARD:
            raise ValueError(f"max_runs must be within 1..{MAX_RUNS_HARD}")
        if rounds < 1 or rounds > MAX_ROUNDS_PER_RUN_HARD:
            raise ValueError(f"max_rounds_per_run must be within 1..{MAX_ROUNDS_PER_RUN_HARD}")
        if days <= 0 or days > MAX_EXPIRY_DAYS:
            raise ValueError(f"expires_in_days must be within (0, {MAX_EXPIRY_DAYS}]")
        if int(no_progress_limit) < 1 or int(no_progress_limit) > 10:
            raise ValueError("no_progress_limit must be within 1..10")
        ts = float(now if now is not None else time.time())
        with self._locked():
            key = self._key(create=True)
            records, seq, prev = self._load(key)
            # One active mandate per (session, goal generation): re-issuing replaces
            # nothing silently; the caller must revoke first.
            for existing in records.values():
                if (
                    str(existing.get("session_id") or "") == sid
                    and str(existing.get("goal_id") or "") == gid
                    and str(existing.get("goal_generation") or "") == str(goal_generation or "")
                    and effective_status(existing, now=ts) == STATUS_ACTIVE
                ):
                    raise ValueError("an active autonomy mandate already exists for this goal")
            record = {
                "mandate_id": "AM-" + secrets.token_hex(8),
                "revision": 1,
                "session_id": sid,
                "goal_id": gid,
                "goal_generation": str(goal_generation or ""),
                "issuer": {
                    "channel": str(issuer.get("channel") or ""),
                    "entry": str(issuer.get("entry") or ""),
                    "human": True,
                },
                "max_runs": runs,
                "runs_used": 0,
                "max_rounds_per_run": rounds,
                "rounds_total": 0,
                "no_progress_limit": int(no_progress_limit),
                "no_progress_streak": 0,
                "progress_digest": "",
                "consumed_handoffs": [],
                "issued_at": ts,
                "expires_at": ts + days * 86400.0,
                "updated_at": ts,
                "status": STATUS_ACTIVE,
                "status_reason": "",
            }
            return self._append(record, seq=seq + 1, prev=prev, key=key)

    def _mutate(self, mandate_id: str, fn: Any, *, now: float | None = None) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        with self._locked():
            if self._absent():
                raise KeyError(f"unknown mandate {mandate_id}")
            key = self._key()
            records, seq, prev = self._load(key)
            current = records.get(str(mandate_id))
            if current is None:
                raise KeyError(f"unknown mandate {mandate_id}")
            updated = dict(current)
            updated.pop("signature", None)
            updated.pop("seq", None)
            updated.pop("prev_sha256", None)
            fn(updated, ts)
            updated["revision"] = int(current.get("revision") or 0) + 1
            updated["updated_at"] = ts
            return self._append(updated, seq=seq + 1, prev=prev, key=key)

    def revoke(self, mandate_id: str, *, reason: str, now: float | None = None) -> dict[str, Any]:
        def _apply(record: dict[str, Any], _ts: float) -> None:
            record["status"] = STATUS_REVOKED
            record["status_reason"] = str(reason or "revoked")

        return self._mutate(mandate_id, _apply, now=now)

    def mark_completed(self, mandate_id: str, *, reason: str, now: float | None = None) -> dict[str, Any]:
        def _apply(record: dict[str, Any], _ts: float) -> None:
            record["status"] = STATUS_COMPLETED
            record["status_reason"] = str(reason or "goal_completed")

        return self._mutate(mandate_id, _apply, now=now)

    def consume_run(
        self, mandate_id: str, *, handoff_key: str, now: float | None = None
    ) -> dict[str, Any]:
        """Consume one continuation run; idempotent per handoff idempotency key."""

        key_text = str(handoff_key or "")
        if not key_text:
            raise ValueError("handoff_key is required")

        def _apply(record: dict[str, Any], ts: float) -> None:
            consumed = [str(x) for x in (record.get("consumed_handoffs") or [])]
            if key_text in consumed:
                return
            if effective_status(record, now=ts) != STATUS_ACTIVE:
                raise ValueError(
                    f"mandate {mandate_id} is not active ({effective_status(record, now=ts)})"
                )
            consumed.append(key_text)
            record["consumed_handoffs"] = consumed[-CONSUMED_KEY_LIMIT:]
            record["runs_used"] = int(record.get("runs_used") or 0) + 1

        return self._mutate(mandate_id, _apply, now=now)

    def note_run_end(
        self,
        mandate_id: str,
        *,
        progress_digest: str,
        rounds: int,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Record the durable progress digest observed at run end and update the fuse."""

        def _apply(record: dict[str, Any], _ts: float) -> None:
            previous = str(record.get("progress_digest") or "")
            digest = str(progress_digest or "")
            if previous and digest == previous:
                record["no_progress_streak"] = int(record.get("no_progress_streak") or 0) + 1
            else:
                record["no_progress_streak"] = 0
            record["progress_digest"] = digest
            record["rounds_total"] = int(record.get("rounds_total") or 0) + max(0, int(rounds))
            if int(record.get("no_progress_streak") or 0) >= int(record.get("no_progress_limit") or 0):
                record["status"] = STATUS_STALLED
                record["status_reason"] = "no_durable_progress"

        return self._mutate(mandate_id, _apply, now=now)

    def get(self, mandate_id: str) -> dict[str, Any] | None:
        with self._locked():
            if self._absent():
                return None
            records, _seq, _prev = self._load(self._key())
            return records.get(str(mandate_id))

    def list_active(self, *, now: float | None = None) -> list[dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        with self._locked():
            if self._absent():
                return []
            records, _seq, _prev = self._load(self._key())
        return [
            record
            for record in records.values()
            if effective_status(record, now=ts) == STATUS_ACTIVE
        ]

    def active_for_session(
        self, session_id: str, *, goal_id: str | None = None, now: float | None = None
    ) -> dict[str, Any] | None:
        """The one active mandate for a session (optionally pinned to a goal)."""

        sid = str(session_id or "")
        if not sid:
            return None
        ts = float(now if now is not None else time.time())
        for record in self.list_active(now=ts):
            if str(record.get("session_id") or "") != sid:
                continue
            if goal_id is not None and str(record.get("goal_id") or "") != str(goal_id):
                continue
            return record
        return None


# ── 机械事实：目标是否未收口 / 是否有持久进展 ────────────────────────────────


def goal_unfinished_facts(audit_dir: str | Path, session_id: str, *, host: Any = None) -> dict[str, Any]:
    """Mechanical Goal/Task facts for one session. ``status`` is known/absent/unknown.

    ``completion_ready`` is the same mechanical gate the model must pass to write
    ``update_goal(complete)``; the program never weakens it.
    """

    out: dict[str, Any] = {
        "status": "unknown",
        "reason": "",
        "goal_id": "",
        "goal_generation": "",
        "goal_status": "",
        "goal_version": None,
        "open_count": None,
        "total": None,
        "ready_ids": [],
        "in_progress_ids": [],
        "completion_ready": False,
        "completion_gate": "",
    }
    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.task_store import TaskStore

        root = Path(audit_dir)
        goal = GoalStore(root).get(prefer_session_id=str(session_id), strict_session=True)
        if not isinstance(goal, dict) or not str(goal.get("id") or ""):
            out.update({"status": "absent", "reason": "no_session_goal"})
            return out
        goal_id = str(goal["id"])
        out["goal_id"] = goal_id
        out["goal_generation"] = str(GoalStore.generation_of(goal) or "")
        out["goal_status"] = str(goal.get("status") or "")
        out["goal_version"] = int(GoalStore.version_of(goal))
        frontier = TaskStore(root).compute_frontier(goal_id)
        out["open_count"] = int(frontier.get("open_count", 0) or 0)
        out["total"] = int(frontier.get("total", 0) or 0)

        def _ids(rows: Any) -> list[str]:
            ids: list[str] = []
            for item in rows or []:
                task = item.get("task") if isinstance(item, dict) and "task" in item else item
                if isinstance(task, dict):
                    ids.append(str(task.get("task_id") or task.get("id") or ""))
                else:
                    ids.append(str(getattr(task, "task_id", "") or getattr(task, "id", "")))
            return [i for i in ids if i][:12]

        out["ready_ids"] = _ids(frontier.get("ready"))
        out["in_progress_ids"] = _ids(frontier.get("in_progress"))
        if out["goal_status"] != "active":
            out.update({"status": "known", "reason": "goal_not_active"})
            return out
        if host is None:
            out["reason"] = "completion_gate_host_unavailable"
            return out
        from llm_loop.introspection.goal_gates import complete_gate

        gate = complete_gate(host, goal_id, {"evidence_refs": []})
        if gate is None:
            out.update({"status": "known", "completion_ready": True})
        else:
            out.update(
                {
                    "status": "known",
                    "completion_ready": False,
                    "completion_gate": str(getattr(gate, "content", "") or "")[:400],
                }
            )
        return out
    except Exception as exc:  # noqa: BLE001 — 事实不可读即未知（调用方 fail-closed）
        out["reason"] = f"goal_facts_unreadable:{type(exc).__name__}"
        return out


def progress_digest(
    audit_dir: str | Path, session_id: str, *, event_store: Any = None
) -> str | None:
    """Hash of durable progress facts; ``None`` when any source is unreadable."""

    try:
        from llm_loop.introspection.goal import GoalStore
        from llm_loop.introspection.task_store import TaskStore

        root = Path(audit_dir)
        goal = GoalStore(root).get(prefer_session_id=str(session_id), strict_session=True)
        if not isinstance(goal, dict) or not str(goal.get("id") or ""):
            return None
        goal_id = str(goal["id"])
        tasks = TaskStore(root).list_for_goal(goal_id)
        rows = sorted(
            f"{t.task_id}:{t.status}:{getattr(t, 'evidence_verification_status', '')}"
            for t in tasks
        )
        parts: dict[str, Any] = {
            "goal_id": goal_id,
            "goal_version": int(GoalStore.version_of(goal)),
            "goal_status": str(goal.get("status") or ""),
            "checkpoints": len(goal.get("checkpoints") or []),
            "tasks": rows,
        }
        if event_store is not None:
            from llm_loop.core.loop.engine_services.overload_exhausted_fact import (
                scan_tool_settlement,
            )

            settlement = scan_tool_settlement(event_store, str(session_id), ref_limit=1)
            if str(settlement.get("status") or "") != "known":
                return None
            parts["settled_tool_count"] = int(settlement.get("settled_count") or 0)
        raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001 — 任何来源不可读即无法证明进展
        return None
