"""L3 协助收件箱：跨会话协助请求的文件式持久化存储（DESIGN-20261105 §4.7 / L3）.

目录约定（与既有 data/interop/dsh_to_lfl、lfl_to_dsh 同构）:
    <data_dir>/interop/session/pending/<id>.json   未决协助请求
    <data_dir>/interop/session/done/<id>.json      终态（resolved / declined / closed / expired）

消息字段:
    {"id","ts","from_session","to_session","lane_id","goal_id",
     "topic","body","need","deadline","state","wake"}

口径:
- need ∈ {"info","block","review"}；state 初始 "pending"，人工应答置 "resolved"/"declined"，
  生命周期自动收口置 "closed"（关联 Goal/Lane 已终态）或 "expired"（超 TTL 未应答）。
  （S1 第 8 条机检 lane_gate._check_s1_08 以 need=="block" 且 state=="pending" 判定阻塞，
  本存储是该检查的数据源。）
- 每条消息一个独立文件: post 用唯一 tmp + os.replace 原子落盘（与 lane.py 同构），
  id 取 uuid4 保证分片互不冲突，多线程并发 post 不丢消息、无需整账本锁。
- done/ 回执为终态权威（写序: 先独占创建 done → 再删 pending）。文件名 stem 即消息身份，
  内容 id 必须与之一致（否则按损坏 fail-closed）。pending 残留 + 合法 done 回执时：
  list_pending/counts 跳过该条（读路径零写副作用，不 unlink）；清理走写路径
  （resolve/auto_settle 幂等补删）与对账路径（reconcile_help_inbox 补删）。
- 损坏判定与 LaneStore 不同但同为如实口径: 单文件不可解析只影响该文件自身，
  list_pending/counts 跳过并经 corrupted_count() 如实计数（不静默失败、也不整体拒绝）；
  resolve 遇损坏文件拒绝应答（fail-closed: 无法安全判定就不改）。
- 收到协助请求 ≠ 获得写权（设计 §4.7 权限边界，本模块只做投递/应答记账）。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import NamedTuple

from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

HELP_NEEDS = ("info", "block", "review")
HELP_DECISIONS = ("resolved", "declined")
# 生命周期自动收口态（非某会话的应答）：closed=关联 Goal/Lane 已终态；expired=超 TTL。
HELP_AUTO_STATES = ("closed", "expired")
HELP_TERMINAL_STATES = HELP_DECISIONS + HELP_AUTO_STATES
# pending 请求的默认最长存活（7 天）；由 help_reconcile 按 ts 判定，超时自动 expired。
HELP_PENDING_TTL_S = 7 * 24 * 3600
# F9-11: 字段长度上限（防超长字段放大收件箱文件与模型上下文）。
HELP_TOPIC_MAX_CHARS = 500
HELP_BODY_MAX_CHARS = 20_000
HELP_RESPONSE_MAX_CHARS = 20_000

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _safe_id(msg_id: str) -> str:
    """消息 id 只允许 [A-Za-z0-9_-]{1,64}。

    id 会直接拼进文件路径：未校验时 "../../x" 可把 resolve 的写入/删除
    引到收件箱目录之外（跨会话通道尤其不能信外部 id）。
    """
    mid = str(msg_id or "").strip()
    if not _ID_RE.match(mid):
        raise HelpInboxError(
            f"非法消息 id（只允许 [A-Za-z0-9_-]，长度 1..64）: {msg_id!r}"
        )
    return mid  # state 终态（应答结果）

_INBOX_REL = ("interop", "session")  # <data_dir>/interop/session/{pending,done}


class HelpInboxError(RuntimeError):
    """非法输入（topic 为空 / need 或 decision 非法 / 应答损坏文件）。"""


class HelpInboxNotFoundError(HelpInboxError):
    """消息不存在: pending/ 与 done/ 下均无该 id。"""


class HelpInboxCorruptionError(HelpInboxError):
    """消息文件损坏，无法安全应答（resolve fail-closed）。"""


class HelpInboxScan(NamedTuple):
    """pending/ 扫描结果（读路径零写副作用）。

    - pending: 计入未决的消息
    - settled_residue: done 已有合法终态回执但仍残留的 pending 条目
    - unconfirmed_ids: done 存在但校验不过（fail-closed，仍计 pending）的 id
    - corrupted: pending 文件损坏数
    """

    pending: list[dict]
    settled_residue: list[dict]
    unconfirmed_ids: list[str]
    corrupted: int


class HelpInbox:
    """文件式协助收件箱: pending/ + done/，一消息一文件（跨会话持久化）."""

    def __init__(self, data_dir: str | Path, *, create: bool = True) -> None:
        base = Path(data_dir).joinpath(*_INBOX_REL)
        self._pending_dir = base / "pending"
        self._done_dir = base / "done"
        if create:
            self._pending_dir.mkdir(parents=True, exist_ok=True)
            self._done_dir.mkdir(parents=True, exist_ok=True)

    # ---------------- 路径 ----------------

    def pending_path(self, msg_id: str) -> Path:
        return self._pending_dir / f"{_safe_id(msg_id)}.json"

    def done_path(self, msg_id: str) -> Path:
        return self._done_dir / f"{_safe_id(msg_id)}.json"

    # ---------------- 写入 ----------------

    def post(
        self,
        *,
        topic: str,
        body: str = "",
        need: str = "info",
        from_session: str = "",
        to_session: str = "",
        lane_id: str = "",
        goal_id: str = "",
        deadline: str = "",
        wake: bool = True,
    ) -> dict:
        """投递一条协助请求到 pending/；返回完整消息 dict（state="pending"）。

        - topic 为空 / need 非法 → HelpInboxError（不静默落盘）。
        - to_session 为空 = 广播（任何会话可消费）；deadline 为不透明字符串（调用方自证格式）。
        - wake 缺省 True：持久化在消息上，供 help_request 发送即触发与心跳巡查补发
          共享同一事实源；显式 wake=False 表示不主动唤醒（保留收件箱可见/人工处理）。
        """
        topic = str(topic or "").strip()
        if not topic:
            raise HelpInboxError("topic 必填（拒绝空 topic）")
        if len(topic) > HELP_TOPIC_MAX_CHARS:
            raise HelpInboxError(f"topic 过长（上限 {HELP_TOPIC_MAX_CHARS} 字符）")
        body_text = str(body or "")
        if len(body_text) > HELP_BODY_MAX_CHARS:
            raise HelpInboxError(f"body 过长（上限 {HELP_BODY_MAX_CHARS} 字符）")
        need = str(need or "")
        if need not in HELP_NEEDS:
            raise HelpInboxError(f"need 仅允许 {HELP_NEEDS}: {need!r}")
        msg: dict = {
            "id": uuid.uuid4().hex[:12],
            "ts": system_local_now().isoformat(),
            "from_session": str(from_session or "").strip(),
            "to_session": str(to_session or "").strip(),
            "lane_id": str(lane_id or "").strip(),
            "goal_id": str(goal_id or "").strip(),
            "topic": topic,
            "body": body_text,
            "need": need,
            "deadline": str(deadline or "").strip(),
            "state": "pending",
            "wake": bool(wake),
        }
        self._atomic_write_json(self.pending_path(msg["id"]), msg)
        return msg

    def resolve(
        self,
        msg_id: str,
        response: str,
        by_session: str = "",
        decision: str = "resolved",
    ) -> dict:
        """应答: pending/<id> → done/<id>，原字段 + response/by_session/resolved_at。

        - decision 仅允许 {"resolved","declined"}；非法 → HelpInboxError。
        - 消息不在 pending/ 且不在 done/ → HelpInboxNotFoundError。
        - 已在 done/（合法终态回执）→ 幂等返回既有记录并补删残留 pending；不覆写历史。
          若本次 response 与既有不同 → 记为迟到补充 late_response/late_by_session/late_at
          （state 保持原终态），返回带 late_response_recorded=True 的视图。
        - 损坏 done/ 或损坏 pending → HelpInboxCorruptionError（不删原文、不改 state）。
        - 写序: 独占创建 done/（uuid tmp → fsync → os.link）再删 pending/；
          并发同 id 的应答只有一个生效，其余读回既有终态（不写坏 done）。
        """
        msg_id = str(msg_id or "").strip()
        if not msg_id:
            raise HelpInboxError("id 必填")
        if decision not in HELP_DECISIONS:
            raise HelpInboxError(f"decision 仅允许 {HELP_DECISIONS}: {decision!r}")
        resp_text = str(response or "")
        if len(resp_text) > HELP_RESPONSE_MAX_CHARS:
            raise HelpInboxError(f"response 过长（上限 {HELP_RESPONSE_MAX_CHARS} 字符）")

        # done/ 优先：done 是终态权威（合法回执需 id 与文件名 stem 一致且 state ∈ 终态）。
        verdict, existing = self.receipt_verdict(msg_id)
        if verdict == "valid":
            self._discard_pending(self.pending_path(msg_id))  # 幂等补删崩溃残留
            if existing is None:
                # receipt_verdict 契约：valid ⇒ entry 非 None；显式窄化供类型检查（fail-closed）
                raise HelpInboxCorruptionError(f"done 消息文件损坏: {self.done_path(msg_id)}")
            return self._record_late_response(msg_id, existing, response, by_session)
        if verdict == "invalid":
            raise HelpInboxCorruptionError(f"done 消息文件损坏: {self.done_path(msg_id)}")
        src = self.pending_path(msg_id)
        if not src.exists():
            raise HelpInboxNotFoundError(f"协助请求不存在: {msg_id}")

        entry = self._load_message(src)
        if entry is None:
            raise HelpInboxCorruptionError(f"pending 消息文件损坏，拒绝应答: {src}")

        entry["state"] = decision
        entry["response"] = resp_text
        entry["by_session"] = str(by_session or "").strip()
        entry["resolved_at"] = system_local_now().isoformat()
        created, existing = self._claim_done_exclusive(msg_id, entry)
        if not created:
            # 并发：另一路 resolve/auto_settle 已落 done —— 不覆盖既有权威回执。
            if existing is None:
                raise HelpInboxCorruptionError(f"done 消息文件损坏: {self.done_path(msg_id)}")
            self._discard_pending(src)
            return existing
        self._discard_pending(src)
        return entry

    def auto_settle(
        self,
        msg: dict,
        *,
        state: str,
        reason_code: str,
        response: str,
        by_session: str = "system:help-reconcile",
        now: str | None = None,
    ) -> dict | None:
        """生命周期收口: pending/<id> → done/<id>，state ∈ {"closed","expired"}。

        这不是某会话的应答，而是收口对账（关联 Goal/Lane 已终态，或 pending 超 TTL）。
        原字段全部保留，仅追加 state/reason_code/response/by_session/resolved_at/
        auto_settled。已存在合法 done 回执或并发抢先落盘时返回 None，不覆盖既有终态，
        并幂等补删残留 pending；既有 done 损坏则不覆盖、不删 pending（fail-closed）。
        写序与 resolve 同构：先 done（独占创建）再删 pending，done/ 为权威。
        """
        if state not in HELP_AUTO_STATES:
            raise HelpInboxError(f"auto state 仅允许 {HELP_AUTO_STATES}: {state!r}")
        msg_id = str(msg.get("id") or "").strip()
        if not msg_id:
            raise HelpInboxError("消息缺少 id")
        verdict, _existing = self.receipt_verdict(msg_id)
        if verdict == "valid":
            self._discard_pending(self.pending_path(msg_id))  # F1: 幂等补删残留
            return None
        if verdict == "invalid":
            return None  # 损坏 done 不覆盖、不删 pending
        entry = dict(msg)
        entry["state"] = state
        entry["reason_code"] = str(reason_code or "")
        entry["response"] = str(response or "")
        entry["by_session"] = str(by_session or "").strip()
        entry["resolved_at"] = str(now) if now else system_local_now().isoformat()
        entry["auto_settled"] = True
        created, _existing = self._claim_done_exclusive(msg_id, entry)
        if not created:
            return None
        self._discard_pending(self.pending_path(msg_id))
        return entry

    # ---------------- 读取（零写副作用） ----------------

    def scan_pending(self) -> HelpInboxScan:
        """扫 pending/ 并判定每条消息的终态回执权威（读路径零写副作用）。

        - 损坏（不可读/不可解析/非 dict/缺 id/内容 id ≠ 文件名 stem）→ corrupted 计数；
        - done/ 有合法终态回执（可解析、内容 id == 文件名 stem、state ∈ 终态）→
          归入 settled_residue（不再计未决；读路径不 unlink，清理见 cleanup_settled_residue）；
        - done/ 存在但校验不过 → fail-closed 仍按 pending 计，并记入 unconfirmed_ids。
        """
        if not self._pending_dir.is_dir():
            return HelpInboxScan([], [], [], 0)
        pending: list[dict] = []
        settled: list[dict] = []
        unconfirmed: list[str] = []
        corrupted = 0
        for path in sorted(self._pending_dir.glob("*.json")):
            entry = self._load_message(path)
            if entry is None:
                corrupted += 1
                continue
            verdict, _receipt = self.receipt_verdict(path.stem)
            if verdict == "valid":
                settled.append(entry)
                continue
            if verdict == "invalid":
                unconfirmed.append(path.stem)
            pending.append(entry)
        return HelpInboxScan(pending, settled, unconfirmed, corrupted)

    def list_pending(
        self,
        need: str | None = None,
        to_session: str | None = None,
    ) -> list[dict]:
        """列未决消息，按 ts 升序（同刻以 id 定序保证确定性）。

        - need 过滤: 精确匹配（None 或空串 = 不过滤）。
        - to_session 过滤: 精确命中或广播消息（to_session 为空）。
        - 损坏文件跳过且计数（见 corrupted_count），不整体失败。
        - 已有合法 done 终态回执的 pending 残留跳过（读路径零写副作用，见 scan_pending）。
        """
        msgs = self.scan_pending().pending
        if need:
            msgs = [m for m in msgs if str(m.get("need") or "") == need]
        if to_session:
            target = str(to_session)
            msgs = [
                m for m in msgs
                if str(m.get("to_session") or "") in ("", target)
            ]
        msgs.sort(key=lambda m: (str(m.get("ts") or ""), str(m.get("id") or "")))
        return msgs

    def counts(self) -> dict:
        """{"pending": 可解析未决数, "blocking": need==block 且 state==pending 数}."""
        msgs = self.scan_pending().pending
        blocking = sum(
            1
            for m in msgs
            if str(m.get("need") or "") == "block"
            and str(m.get("state") or "pending") == "pending"
        )
        return {"pending": len(msgs), "blocking": blocking}

    def corrupted_count(self) -> int:
        """pending/ 下不可读/不可解析/缺 id/id 与文件名不一致的文件数（健康口径）."""
        return self.scan_pending().corrupted

    def list_settled_residue(self) -> list[dict]:
        """pending/ 中 done 已有合法终态回执、但 pending 文件仍残留的条目（只读）."""
        return self.scan_pending().settled_residue

    def receipt_unconfirmed_count(self) -> int:
        """done/ 存在但校验不过（损坏/id 不一致/非终态）的 pending 数（fail-closed 仍计 pending）."""
        return len(self.scan_pending().unconfirmed_ids)

    # ---------------- 终态回执权威 + 幂等清理 ----------------

    def receipt_verdict(self, msg_id: str) -> tuple[str, dict | None]:
        """判定 done/<id>.json 是否构成合法终态回执。

        返回 (verdict, entry): verdict ∈ {"absent","valid","invalid"}。
        valid 需同时满足: 可解析为 dict、内容 id == 文件名 stem、state ∈ HELP_TERMINAL_STATES。
        invalid 表示文件存在但校验不过（fail-closed: 不据此跳过 pending，也不删 pending）。
        """
        msg_id = _safe_id(msg_id)
        done = self.done_path(msg_id)
        try:
            entry = json.loads(done.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return "absent", None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return "invalid", None
        if not isinstance(entry, dict):
            return "invalid", None
        if str(entry.get("id") or "") != msg_id:
            return "invalid", None
        if str(entry.get("state") or "") not in HELP_TERMINAL_STATES:
            return "invalid", None
        return "valid", entry

    def cleanup_settled_residue(self, msg_id: str) -> bool:
        """写/对账路径的幂等补删：仅当合法 done 终态回执存在时删除残留 pending。

        返回 True 表示确实删掉了残留文件；无合法回执或文件已不存在返回 False。
        """
        msg_id = _safe_id(msg_id)
        verdict, _entry = self.receipt_verdict(msg_id)
        if verdict != "valid":
            return False
        return self._discard_pending(self.pending_path(msg_id))

    def _discard_pending(self, src: Path) -> bool:
        try:
            src.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            # done/ 已是权威记录; pending 残留会被 list_pending/counts 按合法回执跳过。
            logger.warning("pending 残留删除失败（done 已落盘）: %s", src, exc_info=True)
            return False

    def _record_late_response(
        self, msg_id: str, existing: dict, response: str, by_session: str
    ) -> dict:
        """F3: 终态已存在时的迟到/补充答复：不覆写原终态，追加 late_* 字段。

        - 与既有 response 相同（或空 response）→ 纯幂等返回既有记录（不写盘）；
        - 否则把本次 response 记为 late_response/late_by_session/late_at（原子替换），
          返回带 late_response_recorded=True 的视图，state 保持原终态。
        """
        resp = str(response or "")
        if not resp or resp in {
            str(existing.get("response") or ""),
            str(existing.get("late_response") or ""),
        }:
            return existing
        updated = dict(existing)
        updated["late_response"] = resp
        updated["late_by_session"] = str(by_session or "").strip()
        updated["late_at"] = system_local_now().isoformat()
        self._atomic_write_json(self.done_path(msg_id), updated)
        return {**updated, "late_response_recorded": True}

    # ---------------- 内部 ----------------

    @staticmethod
    def _load_message(path: Path) -> dict | None:
        """读取单条消息; 不可读/不可解析/非 dict/缺 id/id 与文件名 stem 不一致 → None."""
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(entry, dict) or not entry.get("id"):
            return None
        if str(entry.get("id")) != path.stem:
            return None  # 身份以文件名 stem 为准；内容不一致按损坏 fail-closed
        return entry

    def _write_tmp_json(self, path: Path, payload: dict) -> Path:
        """写唯一命名 tmp（fsync）；调用方负责 os.replace 或 os.link 并清理."""
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False))
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise
        return tmp

    def _claim_done_exclusive(self, msg_id: str, entry: dict) -> tuple[bool, dict | None]:
        """独占创建 done/<id>.json（uuid tmp → fsync → os.link）。

        返回 (created, existing_entry):
        - created=True: 本次写入生效（entry）；
        - created=False: done 已存在（并发/既有终态），existing 为合法回执或 None（损坏）。
        """
        done = self.done_path(msg_id)
        tmp = self._write_tmp_json(done, entry)
        try:
            try:
                os.link(tmp, done)
                return True, None
            except FileExistsError:
                verdict, existing = self.receipt_verdict(msg_id)
                return False, existing if verdict == "valid" else None
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)

    def _atomic_write_json(self, path: Path, payload: dict) -> None:
        """唯一 tmp + os.replace 原子落盘（单消息粒度；并发写互不踩同一 tmp）."""
        tmp = self._write_tmp_json(path, payload)
        try:
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
