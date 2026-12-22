"""L3 协助收件箱单测（help_inbox.py 存储 + tools_help.py 失败口径）.

覆盖: post→list→resolve 生命周期 / blocking 计数 / 损坏跳过与计数 /
非法 need / 多线程并发不丢 / need 与 to_session 过滤 / 工具层 reason_code。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from llm_loop.core.message import ToolResultStatus
from llm_loop.introspection.help_inbox import (
    HELP_BODY_MAX_CHARS,
    HELP_RESPONSE_MAX_CHARS,
    HELP_TOPIC_MAX_CHARS,
    HelpInbox,
    HelpInboxError,
    HelpInboxNotFoundError,
)
from llm_loop.introspection.tools_help import (
    run_help_inbox,
    run_help_request,
    run_help_resolve,
)


@pytest.fixture()
def inbox(tmp_path: Path) -> HelpInbox:
    return HelpInbox(tmp_path)  # tmp_path 即 data_dir，绝不触碰真实 data/interop


class _Host:
    """RegistryHost 最小替身: audit_dir = <data_dir>/audit（与真实装配同构）。"""

    def __init__(self, audit_dir: Path) -> None:
        self.audit_dir = str(audit_dir)
        self.ctx = None


@pytest.fixture()
def host(tmp_path: Path) -> _Host:
    return _Host(tmp_path / "audit")  # tools_help 经 audit_dir.parent 推回 data_dir


def _payload(**overrides) -> dict:
    payload = {"topic": "需要 main head 确认", "body": "rebase 后 tests 挂了", "need": "info"}
    payload.update(overrides)
    return payload


# ---------------- 存储: 生命周期 ----------------

def test_post_list_resolve_roundtrip(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    assert msg["state"] == "pending"
    assert len(msg["id"]) == 12

    items = inbox.list_pending()
    assert [m["id"] for m in items] == [msg["id"]]
    assert items[0]["topic"] == msg["topic"]
    assert inbox.counts() == {"pending": 1, "blocking": 0}

    done = inbox.resolve(msg["id"], "已确认，用 main head=1da78393b", by_session="s2")
    assert done["state"] == "resolved"
    assert done["response"] == "已确认，用 main head=1da78393b"
    assert done["by_session"] == "s2"
    assert done["resolved_at"]
    assert done["topic"] == msg["topic"]  # 原字段保留

    assert inbox.list_pending() == []
    assert not inbox.pending_path(msg["id"]).exists()
    assert inbox.done_path(msg["id"]).exists()
    assert json.loads(inbox.done_path(msg["id"]).read_text(encoding="utf-8"))["state"] == "resolved"


def test_resolve_declined_and_idempotent(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    first = inbox.resolve(msg["id"], "不接", by_session="s2", decision="declined")
    assert first["state"] == "declined"
    # 幂等: 重复应答返回既有终态，不覆写历史
    again = inbox.resolve(msg["id"], "再答一次", by_session="s3", decision="resolved")
    assert again["state"] == "declined"


def test_resolve_missing_raises(inbox: HelpInbox) -> None:
    with pytest.raises(HelpInboxNotFoundError):
        inbox.resolve("no-such-id", "resp")


# ---------------- 存储: 计数与损坏 ----------------

def test_blocking_counts_only_block_pending(inbox: HelpInbox) -> None:
    inbox.post(**_payload(need="block"))
    inbox.post(**_payload(need="info"))
    assert inbox.counts() == {"pending": 2, "blocking": 1}

    blocked = inbox.list_pending(need="block")[0]
    inbox.resolve(blocked["id"], "解除", by_session="s2")
    assert inbox.counts() == {"pending": 1, "blocking": 0}  # 应答后不再阻塞


def test_corrupted_json_skipped_and_counted(inbox: HelpInbox) -> None:
    good = inbox.post(**_payload())
    bad = inbox.pending_path("deadbeef0000")
    bad.write_text("{not-json", encoding="utf-8")  # 故意损坏

    items = inbox.list_pending()
    assert [m["id"] for m in items] == [good["id"]]  # 跳过损坏、不整体失败
    assert inbox.corrupted_count() == 1
    assert inbox.counts() == {"pending": 1, "blocking": 0}

    # resolve 对损坏文件 fail-closed: 不删原文、不改 state
    with pytest.raises(HelpInboxError):
        inbox.resolve("deadbeef0000", "resp")
    assert bad.exists()


def test_invalid_need_raises(inbox: HelpInbox) -> None:
    with pytest.raises(HelpInboxError, match="need"):
        inbox.post(**_payload(need="decision"))  # 设计文档旧口径，现按非法处理
    with pytest.raises(HelpInboxError, match="topic"):
        inbox.post(**_payload(topic="   "))  # 空白 topic 等价缺失


# ---------------- 存储: 并发 ----------------

def test_concurrent_posts_no_loss(inbox: HelpInbox) -> None:
    posted: list[str] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        msg = inbox.post(**_payload(topic=f"并发协助请求 {i}", need="block"))
        with lock:
            posted.append(msg["id"])

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    items = inbox.list_pending()
    assert len(items) == 10  # 不丢
    assert {m["id"] for m in items} == set(posted)
    assert inbox.counts() == {"pending": 10, "blocking": 10}
    assert sorted(m["ts"] for m in items) == [m["ts"] for m in items]  # ts 升序


# ---------------- 存储: 过滤 ----------------

def test_need_and_to_session_filters(inbox: HelpInbox) -> None:
    a = inbox.post(**_payload(topic="a", need="info", to_session="s2"))
    b = inbox.post(**_payload(topic="b", need="block", to_session="s3"))
    c = inbox.post(**_payload(topic="c", need="review"))  # 广播（to_session 空）

    assert [m["id"] for m in inbox.list_pending(need="block")] == [b["id"]]
    assert [m["id"] for m in inbox.list_pending(need="info")] == [a["id"]]

    to_s2 = [m["id"] for m in inbox.list_pending(to_session="s2")]
    assert to_s2 == [a["id"], c["id"]]  # 精确命中 + 广播
    to_s4 = [m["id"] for m in inbox.list_pending(to_session="s4")]
    assert to_s4 == [c["id"]]  # 只有广播可见
    assert len(inbox.list_pending()) == 3  # 无过滤 = 全量


# ---------------- 工具层: 失败口径（不抛宿主） ----------------

def test_tool_request_and_roundtrip_via_audit_dir(host: _Host, tmp_path: Path) -> None:
    result = run_help_request(None, host, {"topic": "借 main head", "body": "rebase 用", "need": "info"})
    assert result.status is ToolResultStatus.SUCCESS
    payload = json.loads(result.content.split("\n", 1)[1])
    msg_id, path = payload["id"], payload["path"]
    # data_dir 推导: audit_dir.parent/interop/session/pending/<id>.json
    assert Path(path) == tmp_path / "interop" / "session" / "pending" / f"{msg_id}.json"
    assert Path(path).exists()

    listing = run_help_inbox(None, host, {})
    assert listing.status is ToolResultStatus.SUCCESS
    data = json.loads(listing.content.split("\n", 1)[1])
    assert data["counts"] == {"pending": 1, "blocking": 0}
    assert data["corrupted"] == 0
    assert [m["id"] for m in data["items"]] == [msg_id]

    resolved = run_help_resolve(None, host, {"id": msg_id, "response": "head=1da78393b"})
    assert resolved.status is ToolResultStatus.SUCCESS
    assert json.loads(resolved.content.split("\n", 1)[1]) == {"id": msg_id, "state": "resolved"}


def test_tool_failure_reason_codes(host: _Host) -> None:
    # 参数缺失 → missing_param
    r1 = run_help_request(None, host, {"topic": "t"})
    assert r1.status is ToolResultStatus.FAILURE and "missing_param" in r1.content
    # 非法 need → bad_param（显式空串同样按非法，不静默取默认）
    r2 = run_help_request(None, host, {"topic": "t", "body": "b", "need": ""})
    assert r2.status is ToolResultStatus.FAILURE and "bad_param" in r2.content
    # 非法 decision → bad_param
    run_help_request(None, host, {"topic": "t", "body": "b"})
    listing = run_help_inbox(None, host, {})
    mid = json.loads(listing.content.split("\n", 1)[1])["items"][0]["id"]
    r3 = run_help_resolve(None, host, {"id": mid, "response": "r", "decision": "maybe"})
    assert r3.status is ToolResultStatus.FAILURE and "bad_param" in r3.content
    # id 不存在 → not_found
    r4 = run_help_resolve(None, host, {"id": "ghost0000000", "response": "r"})
    assert r4.status is ToolResultStatus.FAILURE and "not_found" in r4.content
    # help_inbox 非法 need 过滤 → bad_param
    r5 = run_help_inbox(None, host, {"need": "urgent"})
    assert r5.status is ToolResultStatus.FAILURE and "bad_param" in r5.content


def test_tool_inbox_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import llm_loop.introspection.tools_help as tools_help

    def _boom(data_dir):  # noqa: ANN001 — 构造即 OSError
        raise OSError("read-only filesystem")

    monkeypatch.setattr(tools_help, "HelpInbox", _boom)
    host = _Host(Path("/tmp/audit"))
    for runner, args in (
        (run_help_request, {"topic": "t", "body": "b"}),
        (run_help_inbox, {}),
        (run_help_resolve, {"id": "x", "response": "r"}),
    ):
        result = runner(None, host, args)
        assert result.status is ToolResultStatus.FAILURE
        assert "inbox_unavailable" in result.content


def test_resolve_rejects_path_traversal(tmp_path: Path) -> None:
    """P2-1 回归：外部 id 不得把 resolve 的读/写/删引到收件箱之外。"""
    inbox = HelpInbox(tmp_path / "data")
    with pytest.raises(HelpInboxError):
        inbox.resolve("../../etc/passwd", "x")
    with pytest.raises(HelpInboxError):
        inbox.resolve("a/b", "x")


# ---------------- F1: done 回执权威 + 残留清理（读路径零写副作用） ----------------

def _write_terminal_done(inbox: HelpInbox, msg: dict, *, state: str = "closed") -> None:
    row = dict(msg)
    row["state"] = state
    row["auto_settled"] = True
    inbox.done_path(msg["id"]).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def test_done_receipt_residue_is_hidden_from_reads_without_unlink(inbox: HelpInbox) -> None:
    """F1 残留态：合法 done + 仍存在的 pending → 读路径跳过且不删文件。"""
    msg = inbox.post(**_payload(need="block"))
    _write_terminal_done(inbox, msg)
    assert inbox.pending_path(msg["id"]).exists()

    assert inbox.list_pending() == []
    assert inbox.counts() == {"pending": 0, "blocking": 0}
    assert inbox.corrupted_count() == 0
    assert inbox.receipt_unconfirmed_count() == 0
    assert [m["id"] for m in inbox.list_settled_residue()] == [msg["id"]]
    # 读路径零写副作用：文件仍在磁盘上
    assert inbox.pending_path(msg["id"]).exists()


def test_cleanup_settled_residue_removes_only_with_valid_receipt(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    _write_terminal_done(inbox, msg, state="expired")
    assert inbox.cleanup_settled_residue(msg["id"]) is True
    assert not inbox.pending_path(msg["id"]).exists()
    assert inbox.cleanup_settled_residue(msg["id"]) is False  # 幂等

    live = inbox.post(**_payload())
    assert inbox.cleanup_settled_residue(live["id"]) is False  # 无合法 done 回执不删
    assert inbox.pending_path(live["id"]).exists()


def test_resolve_on_existing_done_cleans_pending_residue(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    row = dict(msg)
    row.update(state="resolved", response="first", by_session="s2")
    inbox.done_path(msg["id"]).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")

    entry = inbox.resolve(msg["id"], "second", by_session="s3")
    assert entry["state"] == "resolved" and entry["response"] == "first"
    assert not inbox.pending_path(msg["id"]).exists()  # 幂等返回 + 补删残留


def test_auto_settle_on_existing_valid_done_cleans_pending_residue(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    _write_terminal_done(inbox, msg, state="closed")
    assert inbox.auto_settle(
        msg, state="expired", reason_code="ttl_expired", response="x"
    ) is None
    assert not inbox.pending_path(msg["id"]).exists()
    assert json.loads(inbox.done_path(msg["id"]).read_text())["state"] == "closed"


def test_invalid_done_receipt_keeps_pending_fail_closed(inbox: HelpInbox) -> None:
    """损坏/校验不过的 done 不算权威：仍是 pending，不删原文。"""
    corrupt = inbox.post(**_payload(need="block"))
    inbox.done_path(corrupt["id"]).write_text("{broken", encoding="utf-8")
    wrong_id = inbox.post(**_payload(need="block"))
    inbox.done_path(wrong_id["id"]).write_text(
        json.dumps({"id": "someone-else", "state": "closed"}), encoding="utf-8"
    )
    wrong_state = inbox.post(**_payload(need="block"))
    inbox.done_path(wrong_state["id"]).write_text(
        json.dumps({"id": wrong_state["id"], "state": "pending"}), encoding="utf-8"
    )

    assert inbox.counts() == {"pending": 3, "blocking": 3}
    assert inbox.receipt_unconfirmed_count() == 3
    # cleanup 不因非法 done 删 pending
    assert inbox.cleanup_settled_residue(corrupt["id"]) is False
    assert inbox.pending_path(corrupt["id"]).exists()
    with pytest.raises(HelpInboxError):
        inbox.resolve(corrupt["id"], "x")
    # auto_settle 不覆盖损坏 done、不删 pending
    assert inbox.auto_settle(corrupt, state="closed", reason_code="r", response="x") is None
    assert inbox.done_path(corrupt["id"]).read_text(encoding="utf-8") == "{broken"
    assert inbox.pending_path(corrupt["id"]).exists()


def test_pending_stem_content_id_mismatch_is_corrupted(inbox: HelpInbox) -> None:
    """F9-15：文件名 stem 是身份；内容 id 不一致按损坏 fail-closed。"""
    inbox.pending_path("aaa").write_text(
        json.dumps({"id": "bbb", "state": "pending", "need": "block"}), encoding="utf-8"
    )
    assert inbox.list_pending() == []
    assert inbox.counts() == {"pending": 0, "blocking": 0}
    assert inbox.corrupted_count() == 1
    with pytest.raises(HelpInboxError):
        inbox.resolve("aaa", "x")


# ---------------- F10: 同一 id 并发 resolve / resolve × auto_settle ----------------

def _parallel_resolve_round(
    inbox: HelpInbox, msg_id: str
) -> tuple[list[dict], list[BaseException]]:
    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        try:
            barrier.wait(timeout=5)
            out = inbox.resolve(msg_id, f"resp-{i}", by_session=f"s{i}")
            with lock:
                results.append(out)
        except BaseException as exc:  # noqa: BLE001 — 测试捕获线程异常
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results, errors


def test_concurrent_resolve_same_id_no_torn_done(inbox: HelpInbox) -> None:
    """F10：两路同时对同一 id resolve → done 是合法 JSON，唯一赢家，不撕裂。"""
    for round_no in range(5):
        msg = inbox.post(**_payload(topic=f"race-{round_no}"))
        results, errors = _parallel_resolve_round(inbox, msg["id"])
        assert not errors, errors
        assert len(results) == 2
        done = json.loads(inbox.done_path(msg["id"]).read_text(encoding="utf-8"))
        assert done["id"] == msg["id"]
        assert done["state"] == "resolved"
        assert done["response"] in ("resp-0", "resp-1")
        # 两路回执都指向同一个权威赢家（不覆盖、不撕裂）
        assert {r["response"] for r in results} == {done["response"]}
        assert not inbox.pending_path(msg["id"]).exists()
        assert not list(inbox.done_path(msg["id"]).parent.glob("*.tmp"))


def _race_resolve_auto_round(inbox: HelpInbox, msg: dict) -> dict:
    barrier = threading.Barrier(2)
    outcome: dict = {}
    errors: list[BaseException] = []

    def do_resolve() -> None:
        try:
            barrier.wait(timeout=5)
            outcome["resolve"] = inbox.resolve(msg["id"], "manual", by_session="s9")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def do_auto() -> None:
        try:
            barrier.wait(timeout=5)
            outcome["auto"] = inbox.auto_settle(
                msg, state="closed", reason_code="goal_complete", response="auto"
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=do_resolve), threading.Thread(target=do_auto)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    outcome["errors"] = errors
    return outcome


def test_resolve_and_auto_settle_race_single_terminal(inbox: HelpInbox) -> None:
    """F10：resolve 与 auto_settle 同时写同一 id → done 单一终态且合法。"""
    for round_no in range(5):
        msg = inbox.post(**_payload(topic=f"race-as-{round_no}"))
        outcome = _race_resolve_auto_round(inbox, msg)
        errors = outcome["errors"]
        assert not errors, errors
        done = json.loads(inbox.done_path(msg["id"]).read_text(encoding="utf-8"))
        assert done["state"] in ("resolved", "closed")
        if done["state"] == "closed":
            assert outcome["auto"] is not None and outcome["auto"]["auto_settled"] is True
            assert outcome["resolve"]["state"] == "closed"
        else:
            assert outcome["auto"] is None
            assert outcome["resolve"]["state"] == "resolved"
        assert not inbox.pending_path(msg["id"]).exists()


# ---------------- F3: 迟到 help_resolve 记为 late_response（不静默丢弃） ----------------

def test_late_resolve_on_auto_settled_records_late_response(inbox: HelpInbox) -> None:
    """F3: 自动收口后迟到的 resolve 不再静默丢弃 response，而是记入 late_* 字段。"""
    msg = inbox.post(**_payload())
    first = inbox.auto_settle(
        msg, state="closed", reason_code="goal_complete", response="auto closed"
    )
    assert first is not None
    late = inbox.resolve(msg["id"], "manual conclusion", by_session="s9")
    assert late["state"] == "closed"  # 原终态不变
    assert late.get("late_response_recorded") is True
    assert late["late_response"] == "manual conclusion"
    assert late["late_by_session"] == "s9"
    assert late["late_at"]
    stored = json.loads(inbox.done_path(msg["id"]).read_text(encoding="utf-8"))
    assert stored["state"] == "closed"
    assert stored["response"] == "auto closed"  # 原 response 保留
    assert stored["late_response"] == "manual conclusion"
    # 同一 late_response 再次提交 → 幂等返回既有记录（不再写盘）
    same = inbox.resolve(msg["id"], "manual conclusion", by_session="s9")
    assert not same.get("late_response_recorded")


def test_late_resolve_on_manual_resolved_keeps_terminal_state(inbox: HelpInbox) -> None:
    msg = inbox.post(**_payload())
    inbox.resolve(msg["id"], "first", by_session="s2")
    late = inbox.resolve(msg["id"], "second", by_session="s3")
    assert late["state"] == "resolved"
    assert late.get("late_response_recorded") is True
    assert late["late_response"] == "second"


def test_help_resolve_tool_reports_late_supplement(host: _Host, tmp_path: Path) -> None:
    inbox = HelpInbox(tmp_path)
    msg = inbox.post(topic="t", body="b")
    inbox.auto_settle(msg, state="expired", reason_code="ttl_expired", response="auto expired")
    result = run_help_resolve(None, host, {"id": msg["id"], "response": "late info"})
    assert result.status is ToolResultStatus.SUCCESS
    assert "迟到" in result.content
    payload = json.loads(result.content.split("\n", 1)[1])
    assert payload["state"] == "expired"
    assert payload["late_response_recorded"] is True


# ---------------- F9-11: 字段长度上限 ----------------

def test_field_length_caps(inbox: HelpInbox) -> None:
    with pytest.raises(HelpInboxError, match="topic"):
        inbox.post(topic="x" * (HELP_TOPIC_MAX_CHARS + 1), body="b")
    with pytest.raises(HelpInboxError, match="body"):
        inbox.post(topic="t", body="y" * (HELP_BODY_MAX_CHARS + 1))
    msg = inbox.post(**_payload())
    with pytest.raises(HelpInboxError, match="response"):
        inbox.resolve(msg["id"], "z" * (HELP_RESPONSE_MAX_CHARS + 1))
    # 边界值允许
    ok = inbox.post(topic="x" * HELP_TOPIC_MAX_CHARS, body="y" * HELP_BODY_MAX_CHARS)
    assert ok["id"]
