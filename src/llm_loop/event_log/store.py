"""D1 事件日志存储 EventStore（design.md §2.2.2-B）.

事件日志按会话组织为 `data/event_logs/<session_id>.jsonl`（append-only，每行一个事件 JSON）。
- `append`: flock 写锁 + O_APPEND 单行写；seq 会话内自动续号（last_seq + 1）；
  目录不可写 → logger.warning 如实记录 + 返回 write_failed 哨兵标注（fail-open，不抛穿主循环）。
- `read`: 按 seq 升序返回全部事件；单行损坏/结构非法如实跳过并计数（不伪造）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from llm_loop.event_log.model import EVENT_MESSAGE_RETRACTED, Event, serialize_event
from llm_loop.event_log.usage_projection import (
    ContinuityEventProjection,
    ExternalExecutionEventProjection,
    SegmentEventProjection,
    SettlementEventProjection,
    TopologyEventProjection,
    UsageEventProjection,
)
from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)
_EVENT_SEQ_RE = re.compile(rb'"seq"\s*:\s*(\d+)')


class EventDurabilityError(RuntimeError):
    """Strict authorization event definitely did not reach append dispatch."""


class EventCommitUncertainError(RuntimeError):
    """Event write attempted; power-loss durability is not established."""

    def __init__(self, event_id: str | None, *, kind: str = "human") -> None:
        self.event_id = event_id
        super().__init__(f"{kind}_event_commit_outcome_uncertain")


def _now_iso() -> str:
    return system_local_now().isoformat()


def _validate_session_id(session_id: str) -> str:
    """事件日志会话ID必须是单个安全文件名组件。"""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("非法 session_id: 不能为空")
    if session_id in {".", ".."} or "/" in session_id or "\\" in session_id or "\x00" in session_id:
        raise ValueError("非法 session_id: 不得包含路径分隔符、NUL 或目录跳转")
    return session_id


class EventStore:
    """事件日志存储（append-only 单一真相源）.

    事件文件布局: `event_logs_dir/<session_id>.jsonl`（单文件）或
    `event_logs_dir/<session_id>/<segment_seq>.jsonl`（多段，滚动后）。
    并发写同会话经会话级稳定锁文件 `<sid>.lock`（flock）兜底——
    P1-1(2026-08-15，审计发现 #9)：滚动检查（含单文件→多段迁移）与追加
    在同一把锁内完成，跨进程并发不再因"检查在锁外"竞态丢事件；
    多段形态追加时 seq 全局续号（活跃段扫描 + 末归档段末事件取大）。
    """

    def __init__(
        self, event_logs_dir: str | Path, *, enabled: bool = True, hook_chain: Any | None = None
    ) -> None:
        self._dir = Path(event_logs_dir)
        # Python 3.13 pathlib interns parsed path components. Session ids are
        # high-cardinality runtime data, so dynamic session paths below use os.path
        # instead of retaining every historical id in the interpreter intern table.
        self._dir_fs = os.fspath(self._dir)
        self._enabled = enabled
        self._hook_chain = hook_chain
        # 最近一次 read 如实跳过的损坏行数（供调用方标注，不伪造）
        self.last_read_skipped: int = 0
        # P1-1: 滚动管理器（None = 不自动滚动，零回归；set_rotate_manager 显式接线）
        self._rotate_manager: Any | None = None
        # P1-1: append 路径滚动检查节流（天级触发需读文件，30s 粒度足够）
        self._rotate_checked_at: OrderedDict[str, float] = OrderedDict()
        self._rotate_checked_at_max_sessions = 512
        self._rotate_checked_guard = threading.Lock()
        # P1-1: 会话级稳定锁的进程内回退（fcntl 不可用时）与锁表守护
        self._fallback_locks: weakref.WeakValueDictionary[str, threading.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._fallback_locks_guard = threading.Lock()
        # Web 状态面（continuity/jobs/queue claim）会高频读取同一 append-only 会话。
        # 大会话若每次都 JSON 全量 replay，会在多标签页轮询下形成 CPU/GIL 放大。
        # 这里只缓存“已解析的机械事件事实”，不做任何语义判断；同进程 append 直接
        # 增量延长缓存，跨进程 append 由 last_seq 失配触发一次重建。最多保留两个
        # 热会话，避免把 EventStore 变成无界内存副本。
        self._read_cache: OrderedDict[str, tuple[int, int, list[Event]]] = OrderedDict()
        self._read_cache_lock = threading.RLock()
        # Single-flight locks are only coordination objects for currently executing
        # cold reads.  The parsed cache above is the bounded retention surface; keeping
        # one strong lock per session would silently turn this table into an all-session
        # index.  Weak values preserve concurrent callers' shared lock while allowing
        # it to disappear as soon as no read owns it.
        self._read_cache_build_locks: weakref.WeakValueDictionary[str, threading.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._read_cache_max_sessions = 2
        # Web page projection needs only retraction declarations, not all tool
        # and provider payloads. Cache only stable source snapshots, bounded by
        # both session count and serialized retained bytes.
        self._retraction_cache: OrderedDict[str, tuple[tuple[object, ...], int, tuple[Event, ...]]] = OrderedDict()
        self._retraction_cache_max_sessions = 16
        self._retraction_cache_max_bytes = 1024 * 1024
        self._usage_projection = UsageEventProjection()
        self._settlement_projection = SettlementEventProjection()
        self._external_execution_projection = ExternalExecutionEventProjection()
        self._continuity_projection = ContinuityEventProjection()
        self._topology_projection = TopologyEventProjection()

    def set_rotate_manager(self, manager: Any | None) -> None:
        """接线滚动管理器（P1-1：append/run 末自动检查滚动；None 解除接线）."""
        self._rotate_manager = manager

    def _note_rotate_checked(self, session_id: str, checked_at: float) -> None:
        """Bound the day-trigger throttle cache; eviction only causes an extra safe check."""
        with self._rotate_checked_guard:
            self._rotate_checked_at[session_id] = checked_at
            self._rotate_checked_at.move_to_end(session_id)
            while len(self._rotate_checked_at) > max(1, int(self._rotate_checked_at_max_sessions)):
                self._rotate_checked_at.popitem(last=False)

    def _last_rotate_checked(self, session_id: str) -> float:
        with self._rotate_checked_guard:
            checked_at = float(self._rotate_checked_at.get(session_id, 0.0))
            if session_id in self._rotate_checked_at:
                self._rotate_checked_at.move_to_end(session_id)
            return checked_at

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _path(self, session_id: str) -> str:
        """单文件形态路径（D1 既有）."""
        session_id = _validate_session_id(session_id)
        return os.path.join(self._dir_fs, f"{session_id}.jsonl")

    def _segment_dir(self, session_id: str) -> str:
        """多段形态目录路径."""
        session_id = _validate_session_id(session_id)
        return os.path.join(self._dir_fs, session_id)

    def _is_multi_segment(self, session_id: str) -> bool:
        """检测是否为多段形态（目录存在）."""
        return os.path.isdir(self._segment_dir(session_id))

    @staticmethod
    def _segment_seq(path: str) -> int:
        return int(os.path.splitext(os.path.basename(path))[0])

    def _active_segment_path(self, session_id: str) -> str:
        """多段形态活跃段路径（最大 segment_seq 文件）."""
        seg_dir = self._segment_dir(session_id)
        try:
            with os.scandir(seg_dir) as entries:
                segments = sorted(
                    (
                        entry.path
                        for entry in entries
                        if entry.is_file() and entry.name.endswith(".jsonl")
                    ),
                    key=self._segment_seq,
                )
        except FileNotFoundError:
            segments = []
        return segments[-1] if segments else os.path.join(seg_dir, "1.jsonl")

    def _all_segment_paths(self, session_id: str) -> list[str]:
        """多段形态全部段路径（按 segment_seq 递增）."""
        seg_dir = self._segment_dir(session_id)
        try:
            with os.scandir(seg_dir) as entries:
                return sorted(
                    (
                        entry.path
                        for entry in entries
                        if entry.is_file() and entry.name.endswith(".jsonl")
                    ),
                    key=self._segment_seq,
                )
        except FileNotFoundError:
            return []

    def history_source_stamp(self, session_id: str) -> tuple[object, ...] | None:
        """Bounded, body-free change hint for Web history (not replay evidence).

        Include every segment's filesystem identity, not only its tail sequence:
        retractions, replacement, truncation and rotation must invalidate a hint.
        Unknown/oversized layouts return None so callers use the normal read path.
        """
        def stamp(path: str) -> tuple[int, int, int, int, int]:
            st = os.stat(path)
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

        try:
            single = self._path(session_id)
            directory = self._segment_dir(session_id)
            try:
                single_stamp = stamp(single)
            except FileNotFoundError:
                single_stamp = None
            try:
                directory_stamp = stamp(directory)
            except FileNotFoundError:
                return (single_stamp, None)
            segments = []
            with os.scandir(directory) as entries:
                for count, entry in enumerate(entries, 1):
                    if count > 128:
                        return None
                    if entry.name.endswith(".jsonl") and entry.is_file():
                        segments.append((entry.name, stamp(entry.path)))
            if stamp(directory) != directory_stamp:
                return None
            return (single_stamp, directory_stamp, tuple(sorted(segments)))
        except (OSError, ValueError):
            return None

    def _ensure_dir(self) -> bool:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            return True
        except OSError as exc:
            logger.warning("事件日志目录创建失败（fail-open）: %s: %s", self._dir, exc)
            return False

    # ── P1-1: 会话级稳定锁（滚动+追加同锁，闭合审计 #9 竞态）──
    @contextmanager
    def _session_flock(self, session_id: str, *, strict: bool = False):
        """会话级稳定锁；append锁失败可降级，物理删除要求strict互斥。

        仅锁获取阶段处理OSError；yield体业务I/O异常必须原样传播，不能误标成锁故障。
        """
        session_id = _validate_session_id(session_id)
        lock_path = os.path.join(self._dir_fs, f"{session_id}.lock")
        try:
            import fcntl
        except ImportError:
            if strict:
                raise EventDurabilityError("cross_process_event_lock_unavailable") from None
            with self._fallback_locks_guard:
                lock = self._fallback_locks.setdefault(session_id, threading.Lock())
            with lock:
                yield
            return

        lock_file = None
        try:
            if strict:
                fd = os.open(
                    lock_path,
                    os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                )
                try:
                    details = os.fstat(fd)
                    if (
                        not stat.S_ISREG(details.st_mode)
                        or details.st_nlink != 1
                        or details.st_uid != os.geteuid()
                        or details.st_mode & 0o022
                    ):
                        raise OSError("untrusted_strict_event_lock")
                    lock_file = os.fdopen(fd, "a", encoding="utf-8")
                except BaseException:
                    if lock_file is None:
                        os.close(fd)
                    raise
            else:
                lock_file = open(  # noqa: SIM115 - lock spans generator yield; closed in finally
                    lock_path, "a", encoding="utf-8"
                )
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            if lock_file is not None:
                lock_file.close()
            if strict:
                raise
            logger.warning("事件日志会话锁不可用（降级无锁写入）: %s", exc)
            yield
            return

        try:
            yield
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                logger.warning("事件日志会话锁释放失败: %s", lock_path, exc_info=True)
            finally:
                lock_file.close()

    def check_rotate(self, session_id: str) -> None:
        """公开滚动检查（引擎 run 末钩子/运维入口）：完整检查不节流，fail-open 不抛."""
        rm = self._rotate_manager
        if rm is None or not self._enabled:
            return
        try:
            with self._session_flock(session_id):
                rm.check_and_rotate(session_id)  # 锁内检查+迁移（审计 #9 竞态闭合）
            self._note_rotate_checked(session_id, time.monotonic())
        except Exception:  # noqa: BLE001 — 滚动失败不影响主流程
            logger.warning("事件日志滚动检查失败（fail-open）: sid=%s", session_id, exc_info=True)

    def _rotate_check_throttled(self, session_id: str) -> None:
        """append 内联滚动检查：大小触发每次查（stat 廉价），天数触发 30s 节流（需读文件）."""
        rm = self._rotate_manager
        if rm is None:
            return
        try:
            p = (
                self._active_segment_path(session_id)
                if self._is_multi_segment(session_id)
                else self._path(session_id)
            )
            size_hit = rm.size_triggered(p)
            now = time.monotonic()
            if size_hit or now - self._last_rotate_checked(session_id) >= 30.0:
                rm.check_and_rotate(session_id)  # 调用方已持会话锁
                self._note_rotate_checked(session_id, now)
        except Exception:  # noqa: BLE001
            logger.warning("事件日志滚动检查失败（fail-open）: sid=%s", session_id, exc_info=True)

    def last_seq(self, session_id: str) -> int:
        """会话内最大 seq（无事件/非法ID返回 0）.

        P1-7(2026-08-15, 性能): 原实现全文件扫描，改为各段尾部读取取大（O(1)）。
        """
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            return 0
        if self._is_multi_segment(session_id):
            last = 0
            for p in self._all_segment_paths(session_id):
                last = max(last, self._tail_last_seq(p))
            return last
        return self._tail_last_seq(self._path(session_id))

    def exists(self, session_id: str) -> bool:
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            return False
        return os.path.exists(self._path(session_id)) or self._is_multi_segment(session_id)

    def delete_session(self, session_id: str) -> int:
        """物理删除单会话全部事件数据；保留稳定锁文件，失败向上抛。"""
        session_id = _validate_session_id(session_id)
        removed = 0
        with self._session_flock(session_id, strict=True):
            single = self._path(session_id)
            if os.path.exists(single):
                os.unlink(single)
                removed += 1
            seg_dir = self._segment_dir(session_id)
            if os.path.exists(seg_dir):
                removed += sum(len(files) for _root, _dirs, files in os.walk(seg_dir))
                shutil.rmtree(seg_dir)
            with self._rotate_checked_guard:
                self._rotate_checked_at.pop(session_id, None)
        self._invalidate_read_cache(session_id)
        return removed

    def append(
        self,
        session_id: str,
        event_type: str,
        payload: dict,
    ) -> Event | None:
        """追加事件（会话级稳定锁覆盖"滚动检查 + 读续号 + 写"临界区；失败 fail-open 返回 None）.

        P1-1(2026-08-15，审计发现 #9)：滚动检查（含单文件→多段迁移）与追加在
        同一把 `<sid>.lock` flock 内完成——跨进程并发写同会话 seq 单调不重号、
        迁移不丢事件。多段形态 seq 全局续号（活跃段 + 末归档段取大）。
        目录不可写 → 如实记录并返回 None（不抛穿主循环）。

        Returns:
            已落盘事件；写入不可用/失败返回 None（调用方经日志感知，不抛穿主循环）。
        """
        if not self._enabled:
            return None
        try:
            session_id = _validate_session_id(session_id)
        except ValueError as exc:
            logger.warning("事件日志拒绝非法 session_id: %s", exc)
            return None
        if not self._ensure_dir():
            return None
        with self._session_flock(session_id):
            # 锁内滚动检查（节流）：大小/天数触发时先迁移再选定写入路径
            self._rotate_check_throttled(session_id)
            # 多段形态写入活跃段，单文件形态写入单文件
            if self._is_multi_segment(session_id):
                p = self._active_segment_path(session_id)
            else:
                p = self._path(session_id)
            try:
                with open(p, "a+", encoding="utf-8") as f:
                    event = self._append_locked(f, session_id, event_type, payload)
            except OSError as exc:
                logger.warning("事件日志写入失败（fail-open）: %s: %s", p, exc)
                return None
        if event is not None:
            self._extend_read_cache(event)
        return event

    def append_durable_human_message(self, session_id: str, payload: dict) -> Event:
        """Strict power-loss fence for signed human ingress (never default-on).

        No file+directory fsync and independent exact readback means no
        authorization. Once a physical append is attempted, an I/O error is
        UNCERTAIN rather than a safely retryable absence.
        """
        if (
            not isinstance(payload, dict)
            or payload.get("role") != "user" or payload.get("source") != "user"
            or not isinstance(payload.get("content"), str)
            or not isinstance(payload.get("metadata"), dict)
            or payload["metadata"].get("origin_layer") != "user_instruction"
            or payload["metadata"].get("program_origin") is not False
        ):
            raise EventDurabilityError("not_authoritative_human_message")
        try:
            session_id = _validate_session_id(session_id)
        except ValueError as exc:
            raise EventDurabilityError("invalid_human_session") from exc
        if not self._enabled or not self._ensure_dir():
            raise EventDurabilityError("human_event_store_unavailable")
        event_dir = os.lstat(self._dir_fs)
        if (
            not stat.S_ISDIR(event_dir.st_mode)
            or event_dir.st_uid != os.geteuid()
            or event_dir.st_mode & 0o022
        ):
            raise EventDurabilityError("human_event_directory_not_trusted")
        event: Event | None = None
        attempted = False
        with self._session_flock(session_id, strict=True):
            self._rotate_check_throttled(session_id)
            path = self._active_segment_path(session_id) if self._is_multi_segment(session_id) else self._path(session_id)
            try:
                flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(path, flags, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as stream:
                    details = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(details.st_mode)
                        or details.st_uid != os.geteuid()
                        or details.st_nlink != 1
                        or details.st_mode & 0o022
                    ):
                        raise EventDurabilityError("human_event_file_not_trusted")
                    attempted = True
                    event = self._append_locked(stream, session_id, "message.appended", payload)
                    if event is None:
                        raise EventCommitUncertainError(None)
                    os.fsync(stream.fileno())
                # Always sync deepest -> ancestors; an unordered set could
                # flush the ancestor before its child directory entry.
                event_root = os.path.abspath(self._dir_fs)
                dirs = dict.fromkeys((
                    os.path.dirname(os.path.abspath(path)),
                    event_root, os.path.dirname(event_root),
                ))
                for directory in dirs:
                    dir_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                reader = EventStore(self._dir, enabled=True)
                matches = [row for row in reader.read(session_id) if row.event_id == event.event_id]
                if reader.last_read_skipped or len(matches) != 1 or matches[0] != event:
                    raise EventCommitUncertainError(event.event_id)
            except EventCommitUncertainError:
                raise
            except OSError as exc:
                if attempted:
                    raise EventCommitUncertainError(event.event_id if event else None) from exc
                raise EventDurabilityError("human_event_not_appended") from exc
        if event is None:
            raise EventCommitUncertainError(None)
        self._extend_read_cache(event)
        return event

    @staticmethod
    def _validate_durable_run_fact(event_type: str, payload: dict) -> None:
        """Pure M5 protocol/identity check before any file operation."""
        from llm_loop.core.durable_run_recovery import (
            FENCED,
            OPENED,
            SCHEMA,
            TERMINAL,
        )

        common = {
            "schema", "run_generation", "authorization_id", "budget_id",
            "budget_revision",
        }
        allowed = {OPENED, FENCED, TERMINAL}
        expected = common | (
            {"outcome", "run_end_event_id"} if event_type == TERMINAL else set()
        )
        if event_type not in allowed or not isinstance(payload, dict) or set(payload) != expected:
            raise EventDurabilityError("invalid_durable_run_fact")
        gen = payload["run_generation"]
        auth = payload["authorization_id"]
        if (
            payload["schema"] != SCHEMA
            or not isinstance(gen, str) or len(gen) != 32
            or any(c not in "0123456789abcdef" for c in gen)
            or not isinstance(auth, str) or len(auth) != 32
            or any(c not in "0123456789abcdef" for c in auth)
            or payload["budget_id"] != "webt1-" + auth
            or type(payload["budget_revision"]) is not int
            or payload["budget_revision"] < 1
        ):
            raise EventDurabilityError("invalid_durable_run_identity")
        if event_type == TERMINAL:
            outcome = payload["outcome"]
            end_id = payload["run_end_event_id"]
            if (
                outcome not in {"completed", "aborted_before_dispatch"}
                or not isinstance(end_id, str)
                or (outcome == "completed" and not end_id)
                or (outcome == "aborted_before_dispatch" and end_id)
            ):
                raise EventDurabilityError("invalid_durable_run_terminal")

    def append_durable_run_fact(
        self, session_id: str, event_type: str, payload: dict
    ) -> Event:
        """Strict, opt-in M5 Run evidence fence (NOT a dispatch authorization).

        Unlike append(), this never fails open. A post-append I/O/readback
        failure is UNCERTAIN and must not trigger another physical action.
        Legacy callers and ordinary run.end retain their existing behavior.
        """
        self._validate_durable_run_fact(event_type, payload)
        try:
            session_id = _validate_session_id(session_id)
        except ValueError as exc:
            raise EventDurabilityError("invalid_durable_run_session") from exc
        if not self._enabled or not self._ensure_dir():
            raise EventDurabilityError("durable_run_event_store_unavailable")
        event_dir = os.lstat(self._dir_fs)
        if (
            not stat.S_ISDIR(event_dir.st_mode)
            or event_dir.st_uid != os.geteuid()
            or event_dir.st_mode & 0o022
        ):
            raise EventDurabilityError("durable_run_event_directory_not_trusted")
        event: Event | None = None
        attempted = False
        with self._session_flock(session_id, strict=True):
            self._rotate_check_throttled(session_id)
            path = (
                self._active_segment_path(session_id)
                if self._is_multi_segment(session_id)
                else self._path(session_id)
            )
            try:
                flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(path, flags, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as stream:
                    details = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(details.st_mode)
                        or details.st_uid != os.geteuid()
                        or details.st_nlink != 1
                        or details.st_mode & 0o022
                    ):
                        raise EventDurabilityError("durable_run_event_file_not_trusted")
                    attempted = True
                    event = self._append_locked(stream, session_id, event_type, payload)
                    if (
                        event is None
                        or event.type != event_type
                        or event.payload != payload
                    ):
                        raise EventCommitUncertainError(
                            event.event_id if event else None, kind="run"
                        )
                    os.fsync(stream.fileno())
                event_root = os.path.abspath(self._dir_fs)
                for directory in dict.fromkeys((
                    os.path.dirname(os.path.abspath(path)),
                    event_root, os.path.dirname(event_root),
                )):
                    dir_fd = os.open(
                        directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                    )
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                reader = EventStore(self._dir, enabled=True)
                matches = [
                    row for row in reader.read(session_id)
                    if row.event_id == event.event_id
                ]
                if reader.last_read_skipped or len(matches) != 1 or matches[0] != event:
                    raise EventCommitUncertainError(event.event_id, kind="run")
            except EventCommitUncertainError:
                raise
            except OSError as exc:
                if attempted:
                    raise EventCommitUncertainError(
                        event.event_id if event else None, kind="run"
                    ) from exc
                raise EventDurabilityError("durable_run_event_not_appended") from exc
        if event is None:
            raise EventCommitUncertainError(None, kind="run")
        self._extend_read_cache(event)
        return event

    def _invalidate_read_cache(self, session_id: str) -> None:
        self._usage_projection.invalidate(session_id)
        self._settlement_projection.invalidate(session_id)
        self._external_execution_projection.invalidate(session_id)
        self._continuity_projection.invalidate(session_id)
        self._topology_projection.invalidate(session_id)
        with self._read_cache_lock:
            self._read_cache.pop(session_id, None)
            self._retraction_cache.pop(session_id, None)
            self._read_cache_build_locks.pop(session_id, None)

    def _read_cache_build_lock(self, session_id: str) -> threading.Lock:
        with self._read_cache_lock:
            return self._read_cache_build_locks.setdefault(session_id, threading.Lock())

    def _extend_read_cache(self, event: Event) -> None:
        """Append one same-process event to an already-hot parsed snapshot.

        This is purely mechanical cache maintenance. Any seq gap invalidates the cache so
        the next reader rebuilds from the durable EventStore rather than guessing.
        """
        sid = event.session_id
        with self._read_cache_lock:
            cached = self._read_cache.get(sid)
            if cached is None:
                return
            last_seq, skipped, events = cached
            if event.seq != last_seq + 1:
                self._read_cache.pop(sid, None)
                return
            events.append(event)
            self._read_cache[sid] = (event.seq, skipped, events)
            self._read_cache.move_to_end(sid)

    def _store_read_cache(
        self, session_id: str, events: list[Event], *, skipped: int
    ) -> None:
        last_seq = events[-1].seq if events else 0
        with self._read_cache_lock:
            self._read_cache[session_id] = (last_seq, skipped, list(events))
            self._read_cache.move_to_end(session_id)
            while len(self._read_cache) > self._read_cache_max_sessions:
                self._read_cache.popitem(last=False)

    def read_cached(self, session_id: str) -> list[Event]:
        """Return an exact point-in-time event snapshot with bounded parsed replay cache.

        ``read()`` remains the uncached canonical replay primitive. This hot-path variant
        is for repeated mechanical status reads. The cache is valid only while the durable
        tail seq is unchanged. Same-process append keeps it incrementally exact; external
        writers are detected by ``last_seq`` and cause one single-flight rebuild.
        """
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            self.last_read_skipped = 0
            return []

        durable_last = self.last_seq(session_id)
        with self._read_cache_lock:
            cached = self._read_cache.get(session_id)
            if cached is not None and cached[0] == durable_last:
                self._read_cache.move_to_end(session_id)
                self.last_read_skipped = cached[1]
                return list(cached[2])

        build_lock = self._read_cache_build_lock(session_id)
        with build_lock:
            durable_last = self.last_seq(session_id)
            with self._read_cache_lock:
                cached = self._read_cache.get(session_id)
                if cached is not None and cached[0] == durable_last:
                    self._read_cache.move_to_end(session_id)
                    self.last_read_skipped = cached[1]
                    return list(cached[2])

            events = self.read(session_id)
            skipped = int(self.last_read_skipped or 0)
            # If a cross-process writer appended while the rebuild was reading, do not
            # publish a stale cache entry. Returning the point-in-time read is no weaker
            # than the historical read() contract; the next poll rebuilds immediately.
            after_last = self.last_seq(session_id)
            if (events[-1].seq if events else 0) == after_last:
                self._store_read_cache(session_id, events, skipped=skipped)
            return events

    def read_usage_events(self, session_id: str) -> list[Event]:
        """Read only accounting events; reuse unchanged segments, not full transcripts.

        The canonical replay remains the fallback for unstable/unknown layouts.
        This projection is for display statistics, never an authorization proof.
        """
        return self._read_projected_events(session_id, self._usage_projection)

    def read_settlement_events_for_display(self, session_id: str) -> list[Event]:
        """Read only receipt/commit events; never a settlement authorization proof."""
        return self._read_projected_events(session_id, self._settlement_projection)

    def read_external_execution_events_for_display(self, session_id: str) -> list[Event]:
        """Read only job lifecycle events; never a launch, kill or reclaim proof."""
        return self._read_projected_events(session_id, self._external_execution_projection)

    def read_topology_events_for_display(self, session_id: str) -> list[Event]:
        """Read topology facts for Web display, not ownership authorization."""
        return self._read_projected_events(session_id, self._topology_projection)

    def read_continuity_events_for_display(self, session_id: str) -> list[Event]:
        """Read compact continuity facts, not execution-recovery authority."""
        return self._read_projected_events(session_id, self._continuity_projection)

    def _read_projected_events(
        self, session_id: str, projection: SegmentEventProjection,
    ) -> list[Event]:
        session_id = _validate_session_id(session_id)
        with self._read_cache_build_lock(session_id):
            # One bounded retry handles a concurrent append/rotation without
            # throwing away the already verified sealed-segment projections.
            for _ in range(2):
                before = self.history_source_stamp(session_id)
                if before is None:
                    break
                try:
                    paths = (self._all_segment_paths(session_id)
                             if self._is_multi_segment(session_id) else [self._path(session_id)])
                    events = projection.read(session_id, paths, self._parse_line)
                    if before == self.history_source_stamp(session_id):
                        return events
                except (OSError, ValueError):
                    continue
            # read() itself delegates to _read_matching without a predicate;
            # it does not apply message retractions or other presentation folds.
            # Keep the same raw canonical semantics for every display projection,
            # but transform matching rows before retaining them in memory.
            return self._read_matching(session_id, projection.accepts, transform=projection.project)

    def read_message_retractions(self, session_id: str) -> list[Event]:
        """Read exact retraction declarations for Web pages without full replay.

        Scan canonical JSONL in source order, retaining only matching events.
        The cheap substring filter is lossless for valid JSON: ASCII event type
        characters can only be literal or Unicode-escaped. Escaped/ambiguous
        rows are parsed normally. This is not an audit or authorization proof.
        A changing or unreadable source is never cached as complete.
        """
        if not self._enabled:
            return []
        session_id = _validate_session_id(session_id)
        with self._read_cache_build_lock(session_id):
            before = self.history_source_stamp(session_id)
            with self._read_cache_lock:
                cached = self._retraction_cache.get(session_id)
                if before is not None and cached is not None and cached[0] == before:
                    self._retraction_cache.move_to_end(session_id)
                    return list(cached[2])
                self._retraction_cache.pop(session_id, None)
            paths = self._all_segment_paths(session_id) if self._is_multi_segment(session_id) else [self._path(session_id)]
            events: list[Event] = []
            retained_bytes = 0
            complete = True
            for path in paths:
                try:
                    with open(path, encoding="utf-8") as source:
                        for line in source:
                            if EVENT_MESSAGE_RETRACTED not in line and "\\u" not in line:
                                continue
                            event = self._parse_line(line.strip())
                            if event is not None and event.type == EVENT_MESSAGE_RETRACTED:
                                events.append(event)
                                retained_bytes += len(line.encode("utf-8"))
                except FileNotFoundError:
                    # A genuinely absent single-file source is a normal empty
                    # history; a rotation/deletion is caught by the stamp check.
                    if self._is_multi_segment(session_id):
                        complete = False
                except OSError as exc:
                    complete = False
                    logger.warning("撤回事件读取失败: %s: %s", path, exc)
                    # Match the canonical single-file read's failure semantics.
                    if not self._is_multi_segment(session_id):
                        return []
            events.sort(key=lambda event: event.seq)
            if (complete and before is not None and before == self.history_source_stamp(session_id)
                    and retained_bytes <= self._retraction_cache_max_bytes):
                with self._read_cache_lock:
                    self._retraction_cache[session_id] = (before, retained_bytes, tuple(events))
                    self._retraction_cache.move_to_end(session_id)
                    while (len(self._retraction_cache) > self._retraction_cache_max_sessions
                           or sum(entry[1] for entry in self._retraction_cache.values()) > self._retraction_cache_max_bytes):
                        self._retraction_cache.popitem(last=False)
            return events

    @staticmethod
    def _reverse_event_lines(stream) -> Iterator[bytes]:
        """Reverse JSONL scan with bounded reads; safe if a writer truncates a file.

        Unlike mmap, a concurrent in-place truncate cannot SIGBUS the Web worker.
        A short read ends the snapshot instead of emitting a partial event.
        """
        pos = os.fstat(stream.fileno()).st_size
        tail = b""
        while pos > 0:
            size = min(65536, pos)
            pos -= size
            stream.seek(pos)
            chunk = stream.read(size)
            if len(chunk) != size:
                return
            parts = (chunk + tail).split(b"\n")
            tail = parts[0]
            yield from (line for line in reversed(parts[1:]) if line)
        if tail:
            yield tail

    def read_seqs(self, session_id: str, seqs: set[int]) -> dict[int, Event]:
        """Find exact event seqs without replaying an entire long session.

        This is a read-only UI hydration path, not an integrity audit. Newest segments
        and rows are inspected first; an unreadable/missing row stays absent rather
        than inventing a terminal message. It never populates the full replay cache.
        """
        if not self._enabled:
            return {}
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            return {}
        wanted = {seq for seq in seqs if type(seq) is int and seq > 0}
        if not wanted:
            return {}
        wanted_bytes = {str(seq).encode("ascii") for seq in wanted}
        paths = (
            self._all_segment_paths(session_id)
            if self._is_multi_segment(session_id)
            else [self._path(session_id)]
        )
        found: dict[int, Event] = {}
        for path in reversed(paths):
            try:
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or not info.st_size:
                        continue
                    for raw in self._reverse_event_lines(stream):
                        if len(found) == len(wanted):
                            break
                        raw = raw.strip()
                        if not raw or not any(
                            match.group(1) in wanted_bytes
                            for match in _EVENT_SEQ_RE.finditer(raw)
                        ):
                            continue
                        try:
                            event = self._parse_line(raw.decode("utf-8"))
                        except UnicodeDecodeError:
                            continue
                        if (
                            event is not None
                            and event.session_id == session_id
                            and event.seq in wanted
                            and event.seq not in found
                        ):
                            found[event.seq] = event
            except FileNotFoundError:
                continue  # missing/rotated segment: absence is not a synthetic event
            except (OSError, ValueError) as exc:
                logger.warning("事件日志精确序号读取失败: %s: %s", path, exc)
            if len(found) == len(wanted):
                break
        return found

    @staticmethod
    def _tail_last_seq(path: str | os.PathLike[str]) -> int:
        """append-only 事件文件尾部最后一条事件的 seq（O(1)，不扫描全文件）.

        P1-7(2026-08-15, 性能): 原实现为求最大 seq 逐行扫描整个文件——大会话
        压缩归档对每条消息单独 append 事件时，每次 append 都 O(文件行数)，总耗时
        O(n²)，实测 625 次 append 累积 62s 阻塞主循环（本地/云端同样受影响）。
        事件文件 append-only 且 seq 单调递增，最大 seq 必在文件尾部——反向读取
        尾部块解析最后一条完整事件即可；块内首行可能不完整（被截断），从第二行
        起解析，解析不出则扩大读取窗口直至找到有效事件。跨进程并发一致性由
        调用方持有的会话级 flock 保证。
        """
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                if size == 0:
                    return 0
                read_len = 0
                while read_len < size:
                    read_len = min(size, read_len + 65536)
                    f.seek(size - read_len)
                    chunk = f.read(read_len).decode("utf-8", errors="replace")
                    lines = chunk.splitlines()
                    # 块起点未达文件头时首行可能是上一行的尾部（被截断），跳过；
                    # 块起点达文件头时首行必为完整行（文件头开始）
                    candidates = lines if read_len >= size else lines[1:]
                    for line in reversed(candidates):
                        line = line.strip()
                        if not line:
                            continue
                        ev = EventStore._parse_line(line)
                        if ev is not None:
                            return ev.seq
            return 0
        except OSError:
            return 0

    def _global_last_seq_locked(self, f, session_id: str) -> int:
        """稳定锁内取会话全局最大 seq：活跃段尾部读取 + 末归档段尾部取大（O(1)）.

        f 参数保留（调用方已持锁持有文件句柄），实现不再依赖 f 内容——
        原全文件扫描在连续 append 场景下 O(n²) 拖垮主循环（P1-7 修复）。
        """
        last = 0
        if self._is_multi_segment(session_id):
            last = self._tail_last_seq(self._active_segment_path(session_id))
        else:
            last = self._tail_last_seq(self._path(session_id))
        segs = self._all_segment_paths(session_id)
        if len(segs) >= 2:  # 多段形态且有归档段
            last_arch = self._tail_last_seq(segs[-2])
            if last_arch > last:
                last = last_arch
        return last

    def _append_locked(
        self,
        f,
        session_id: str,
        event_type: str,
        payload: dict,
    ) -> Event | None:
        """锁内执行：全局续号（多段取全局最大）→ 分配新 seq → 追加写（O_APPEND 语义）."""
        last = self._global_last_seq_locked(f, session_id)
        event = Event(
            event_id=str(uuid.uuid4()),
            session_id=session_id,
            seq=last + 1,
            type=event_type,
            ts=_now_iso(),
            payload=payload,
        )
        # D4 pre-step 钩子链（默认空零行为；filter 丢弃返回 None 不写入）
        chain = self._hook_chain
        if chain is not None:
            processed, audits = chain.process(event)
            if processed is None:
                self._write_hook_audit(audits)
                return None  # 被过滤：不写事件日志
            event = processed
            if audits:
                self._write_hook_audit(audits)
        f.write(serialize_event(event) + "\n")
        f.flush()
        return event

    def append_event(self, session_id: str, event: Event) -> Event | None:
        """追加预构造事件（重分配 seq + event_id + session_id，保留 type/ts/payload）.

        用于 fork 物理复制：保留源事件 type/ts/payload 原值，仅重分配 seq（last_seq+1）、
        event_id（新 uuid4）、session_id（新会话 ID）。fail-open 语义同 ``append``。
        """
        if not self._enabled:
            return None
        try:
            session_id = _validate_session_id(session_id)
        except ValueError as exc:
            logger.warning("事件日志拒绝非法 session_id: %s", exc)
            return None
        if not self._ensure_dir():
            return None
        # P1-1: 与 append 同一把会话级稳定锁（fork 复制目标可能是多段形态）
        with self._session_flock(session_id):
            if self._is_multi_segment(session_id):
                p = self._active_segment_path(session_id)
            else:
                p = self._path(session_id)
            try:
                with open(p, "a+", encoding="utf-8") as f:
                    new_event = self._append_event_locked(f, session_id, event)
            except OSError as exc:
                logger.warning("事件日志写入失败（fail-open）: %s: %s", p, exc)
                return None
        return new_event

    def _append_event_locked(self, f, session_id: str, event: Event) -> Event:
        """锁内执行：全局续号 → 重分配 → 追加写（保留 type/ts/payload）."""
        last = self._global_last_seq_locked(f, session_id)
        new_event = Event(
            event_id=str(uuid.uuid4()),
            session_id=session_id,
            seq=last + 1,
            type=event.type,
            ts=event.ts,
            payload=event.payload,
        )
        f.write(serialize_event(new_event) + "\n")
        f.flush()
        self._extend_read_cache(new_event)
        return new_event

    def read_source_files(self, session_id: str) -> list[tuple[str, bytes]]:
        """Explicit exact-byte read surface; never skip errors, parse, write or run hooks.

        Ordinary read/read_cached retain their existing fail-open semantics.
        Snapshot consumers own row integrity and concurrent-capture validation.
        """
        session_id = _validate_session_id(session_id)
        paths = self._all_segment_paths(session_id) if self._is_multi_segment(session_id) else (
            [self._path(session_id)] if os.path.exists(self._path(session_id)) else []
        )
        root = self._dir.resolve()
        captured = []
        for filename in paths:
            source = Path(filename).resolve()
            source.relative_to(root)
            captured.append((os.path.relpath(filename, self._dir_fs), source.read_bytes()))
        return captured

    def read(self, session_id: str) -> list[Event]:
        """读全部事件（按 seq 升序；损坏行如实跳过；文件不存在/非法ID返回空列表）.

        多段形态时跨段合并——按 segment_seq 递增依次读取各段事件，合并后按 seq 升序返回。
        """
        return self._read_matching(session_id, None)

    def read_matching(
        self, session_id: str, predicate: Callable[[Event], bool],
    ) -> list[Event]:
        """Fresh canonical read, retaining only matching events.

        Parse every row exactly as read() does, including malformed-row counts
        and single/multi-segment failure behavior. No cached or inferred facts.
        The retained list is sorted by seq, as with filtering read() afterward.
        """
        return self._read_matching(session_id, predicate)

    def _read_matching(
        self, session_id: str, predicate: Callable[[Event], bool] | None,
        *, transform: Callable[[Event], Event] | None = None,
    ) -> list[Event]:
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            self.last_read_skipped = 0
            return []
        # 多段形态：跨段合并
        if self._is_multi_segment(session_id):
            events: list[Event] = []
            skipped = 0
            for p in self._all_segment_paths(session_id):
                try:
                    with open(p, encoding="utf-8") as f:
                        for raw in f:
                            line = raw.strip()
                            if not line:
                                continue
                            event = self._parse_line(line)
                            if event is not None:
                                if predicate is None or predicate(event):
                                    events.append(transform(event) if transform is not None else event)
                            else:
                                skipped += 1
                except OSError as exc:
                    logger.warning("事件日志读取失败（fail-open）: %s: %s", p, exc)
            self.last_read_skipped = skipped
            events.sort(key=lambda e: e.seq)
            return events
        # 单文件形态（D1 既有）
        p = self._path(session_id)
        if not os.path.exists(p):
            return []
        events: list[Event] = []
        skipped = 0
        try:
            with open(p, encoding="utf-8") as f:
                for raw in f:
                    line = raw.strip()
                    if not line:
                        continue
                    event = self._parse_line(line)
                    if event is not None:
                        if predicate is None or predicate(event):
                            events.append(transform(event) if transform is not None else event)
                    else:
                        skipped += 1  # 损坏行：如实跳过并计数（不伪造）
        except OSError as exc:
            logger.warning("事件日志读取失败（fail-open）: %s: %s", p, exc)
            return []
        self.last_read_skipped = skipped
        events.sort(key=lambda e: e.seq)
        return events

    def read_after(
        self,
        session_id: str,
        offsets: Mapping[str, int | list[int | str] | tuple[int, str | None]],
        *,
        predicate: Callable[[Event], bool] | None = None,
    ) -> tuple[list[Event], dict[str, list[int | str]], int] | None:
        """增量尾读（Owner 22:34 P0：Web 活跃态 CPU 治理——seq/offset 增量索引）.

        语义（append-only 事实流上的安全增量）：
        - ``offsets`` 映射 段名→[字节偏移, 段首摘要]，兼容旧版整数偏移。
          已知段且当前 size ≥ offset →
          ``seek(offset)`` 只解析增量；未知段（新段）→ 全读；已知段 size < offset
          （轮转/截断/损坏）→ 返回 ``None``（调用方必须回退 ``read_matching`` 全量）。
        - 返回 ``(events, new_offsets, skipped_delta)``；``events`` 已按 seq 排序且
          仅含 ``predicate`` 命中行。``skipped_delta`` 是本次增量内的损坏行数——
          历史行的损坏状态由上一次全量读确认（增量语义下由调用方状态维护）。
        - 任何 OSError/不确定形态 → ``None``（fail-safe：调用方回退全量，正确性优先）。
        - 与 ``read_matching`` 的关系：增量是性能路径，不是替代——首次/回退永远全量。
        """
        try:
            session_id = _validate_session_id(session_id)
        except ValueError:
            return None
        paths: list[str]
        if self._is_multi_segment(session_id):
            paths = list(self._all_segment_paths(session_id))
            if not paths and offsets:
                # R9 patch 10b076e81ee8 P2-1：先前读过（offsets 非空）而今段全消失
                # （轮转/清空/目录被清）——增量不可信 → None 全量回退，绝不以空冒充。
                return None
        else:
            p = self._path(session_id)
            if not os.path.exists(p):
                if offsets:
                    # 同上：数据曾存在而今文件消失——fail-safe 回退全量。
                    return None
                # 从未存在：与 read_matching 一致返回空基线（offsets 亦空）。
                return [], {}, 0
            paths = [p]
        events: list[Event] = []
        skipped_delta = 0
        new_offsets: dict[str, list[int | str]] = {}
        for seg_path in paths:
            path = Path(seg_path)
            name = path.name
            try:
                size = path.stat().st_size
            except OSError:
                return None
            # 段身份锚：段起始 64 字节的 sha256 前 16 hex——同名段被删除重建时
            # （R9 patch 7ea39e185f02 P2-2）内容身份不符 → None 全量回退。
            try:
                with open(path, "rb") as head_f:
                    head_sha = hashlib.sha256(head_f.read(64)).hexdigest()[:16]
            except OSError:
                return None
            rec = offsets.get(name, 0)
            if isinstance(rec, (list, tuple)):
                if len(rec) != 2 or rec[1] != head_sha:
                    # 已有锚点必须与当前段匹配，否则回退全量。
                    return None
                start = rec[0]
            else:
                start = rec
            if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= size:
                return None
            try:
                # 二进制读：readline+tell 为精确字节偏移（行迭代器缓冲 tell 会超前，
                # R9 patch 7ea39e185f02 P2-1 实证）；撕裂尾行（无 \n）不解析、offset
                # 不越过——写者补完换行后下轮重读。解码失败按损坏行如实计数。
                with open(path, "rb") as f:
                    if start:
                        f.seek(start)
                    last_complete = start
                    while True:
                        raw = f.readline()
                        if not raw:
                            break
                        if not raw.endswith(b"\n"):
                            break  # 撕裂尾行：不消费、不推进
                        last_complete = f.tell()
                        line = raw.strip()
                        if not line:
                            continue
                        try:
                            line_text = raw.decode("utf-8")
                        except UnicodeDecodeError:
                            skipped_delta += 1
                            continue
                        event = self._parse_line(line_text)
                        if event is None:
                            skipped_delta += 1
                            continue
                        if predicate is None or predicate(event):
                            events.append(event)
                    new_offsets[name] = [last_complete, head_sha]
            except OSError:
                return None
        events.sort(key=lambda e: e.seq)
        return events, new_offsets, skipped_delta

    def _write_hook_audit(self, audits: list) -> None:
        """写钩子审计到 _hook_audit.jsonl（append-only，不含原始 payload 敏感内容）."""
        if not audits:
            return
        import json as _json

        p = self._dir / "_hook_audit.jsonl"
        try:
            with p.open("a", encoding="utf-8") as f:
                for a in audits:
                    f.write(
                        _json.dumps(
                            {
                                "hook_name": a.hook_name,
                                "action_type": a.action_type,
                                "event_meta": a.event_meta,
                                "reason": a.reason,
                                "transformed_from": a.transformed_from,
                                "fail_open": a.fail_open,
                            },
                            ensure_ascii=False,
                        )
                       .replace("\n", " ")
                        + "\n"
                    )
        except OSError as exc:
            logger.warning("钩子审计写入失败（fail-open）: %s", exc)

    @staticmethod
    def _parse_line(line: str) -> Event | None:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        try:
            return Event(
                event_id=str(data["event_id"]),
                session_id=str(data["session_id"]),
                seq=int(data["seq"]),
                type=str(data["type"]),
                ts=str(data["ts"]),
                payload=data.get("payload") or {},
            )
        except (KeyError, ValueError, TypeError):
            return None

