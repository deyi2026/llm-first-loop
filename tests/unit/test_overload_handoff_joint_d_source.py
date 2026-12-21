"""V12-P0-529-B3 联合验证：D 真实源码（client/engine/factory/errors）+ B 真实 Web 队列/路由/runner。

组合树建在 tmp 目录（两边 worktree 之外）：D 的 src/llm_loop 全量（含 D 未提交 diff）
+ B 的真实 web 文件覆盖。D 的 worktree 与 lane 不被写入；B 的文件不进 D 的 lane。
D 树缺失时如实 skip（联合验证需要 D 真实源码在场，不以替身冒充）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_B_WORKTREE = Path(__file__).resolve().parents[2]
_REPO = _B_WORKTREE.parents[1]
_D_WORKTREE = Path(
    os.environ.get("LFL_D_WORKTREE", str(_REPO / ".worktrees" / "longrun-l01-l02-20261204"))
)
_B_WEB_FILES = (
    # routes.py 直接 import .attachment_admission（main 153 附件准入）；组合树必须
    # 带上，否则在 D 的旧 src 上 import 期 ModuleNotFoundError。
    "attachment_admission.py",
    # routes.py 从 .attachments 导入 AttachmentTooLargeError：web 版从
    # memory.attachments 重导出，D 树旧版没有该异常类，必须一并覆盖。
    "attachments.py",
    "human_turn_queue.py",
    "overload_handoff.py",
    "queue_recovery.py",
    "routes.py",
    "schemas.py",
    "yield_continuation.py",
    "__init__.py",
)
# web/attachments.py 重导出的 AttachmentTooLargeError 定义在 memory/attachments.py
# （B 侧新增）；只覆盖 web 会在 import 期 ImportError，故同树带上 B 的 memory 版本。
_B_MEMORY_FILES = ("attachments.py",)
# routes.py 现从 llm_loop.core.loop.runner 导入 WorkspaceAdmissionBusyError（B 侧新增：
# epoch-bound workspace 准入等锁超时不再冒充 session_busy）；组合树若只覆盖 B 的 web
# 文件，D 的旧 runner 没有该符号 → import 期 ImportError，故同树带上 B 的
# core/loop/runner.py。
_B_CORE_LOOP_FILES = ("runner.py",)
_D_PROVENANCE_FILES = (
    "core/loop/engine.py",
    "factory.py",
    "llm/client.py",
    "llm/errors.py",
)

_INNER = r'''
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import llm_loop.web.human_turn_queue as hq_mod
from llm_loop import factory
from llm_loop.core.loop.engine import LoopEngine
from llm_loop.core.run_context import current_run_generation
from llm_loop.event_log.store import EventStore
from llm_loop.llm.errors import LLMHTTPError
from llm_loop.web import overload_handoff as oh
from llm_loop.web.human_turn_queue import HumanTurnQueue

import inspect

BASE = Path(sys.argv[1])


class _Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


clock = _Clock()
hq_mod._now = clock

receipt = {"checks": {}, "provenance": {}}
sig = inspect.signature(factory.build_engine)
receipt["checks"]["d_factory_accepts_overload_handoff_queue"] = (
    "overload_handoff_queue" in sig.parameters
)
receipt["checks"]["d_engine_has_exhaustion_recorder"] = hasattr(
    LoopEngine, "_record_overload_exhaustion_handoff"
)

store = EventStore(BASE / "events")
hq = HumanTurnQueue(BASE / "queue")
eng = LoopEngine.__new__(LoopEngine)
eng._event_store = store
assert oh.bind_overload_handoff_queue(eng, hq) is True
assert eng.overload_handoff_queue is hq

SID = "sess-joint-bound"


CLIENT_FACTS = {
    "provider": "minimax",
    "model": "minimax/M4",
    "wire_protocol": "openai",
    "physical_attempts": 3,
    "overload_retries_used": 2,
    "overload_retry_max": 2,
    "attempt_cap": 3,
    "output_seen": False,
    "output_seen_source": "observed",
    "output_budget": {
        "output_budget_tokens": None,
        "output_budget_source": "model_default",
        "output_budget_explicit": False,
        "output_budget_bounded_by": [],
        "output_budget_notes": [],
        "output_budget_blocked_reason": None,
    },
}


def exhausted(status=529, attempts=2, retry_after=12.0):
    exc = LLMHTTPError(
        "HTTP %d: Overloaded" % status,
        status_code=status,
        body='{"error":{"type":"overloaded_error"}}',
        provider="minimax",
        retry_after_seconds=retry_after,
    )
    exc.overload_attempts = attempts
    exc.overload_abort_reason = "exhausted"
    exc.overload_exhausted = True
    exc.overload_facts = dict(CLIENT_FACTS)
    return exc


def make_engine(store, hq=None):
    """D 侧真实事实路径所需的最小 engine（与 D 侧联合契约测试同构）。"""
    eng = LoopEngine.__new__(LoopEngine)
    eng._event_store = store
    eng.overload_handoff_queue = hq
    if hq is not None:
        # 生产同口径：记录器随唯一账本一并绑定（engine 不 import web 账本模块）。
        assert oh.bind_overload_handoff_queue(eng, hq) is True
    bucket = SimpleNamespace(
        current_turn_ref=0,
        cancel_reason="",
        active_run_ingress_event_seq=None,
        overload_exhausted_fact_recorded=False,
        fallback_receipt=None,
    )
    eng._run_state = lambda: bucket
    eng.settings = SimpleNamespace(
        max_iterations=500,
        max_iterations_source="historical_default",
        data_dir=str(BASE / "data"),
    )
    eng.runtime = None
    eng._runtime_params = SimpleNamespace(_runtime_max_iterations=lambda: 500)
    return eng, bucket


def record_fact(engine, session_id, generation, status, turn_metadata, rounds=47):
    """走 D 侧真实事实路径（run 终态前持久化 overload.exhausted）。"""
    token = current_run_generation.set(generation)
    try:
        sess = SimpleNamespace(
            messages=[SimpleNamespace(metadata=dict(turn_metadata))], model_override=None
        )
        return engine._record_overload_exhausted_fact(
            session_id=session_id,
            exc=exhausted(status),
            rounds=rounds,
            sess=sess,
            turn_metadata=turn_metadata,
        )
    finally:
        current_run_generation.reset(token)


def record_handoff(engine, session_id, generation, status, turn_metadata, rounds=47):
    token = current_run_generation.set(generation)
    try:
        return engine._record_overload_exhaustion_handoff(
            session_id=session_id,
            exc=exhausted(status),
            rounds=rounds,
            turn_metadata=turn_metadata,
        )
    finally:
        current_run_generation.reset(token)


store.append(SID, "session.created", {})
for status in (429, 503, 529):
    item = hq.enqueue(SID, "task-%d" % status, model="minimax/M4", origin="", origin_operation_id="")
    claimed = hq.dispatch_claim(SID, claimed_by="web")
    assert claimed["queue_id"] == item["queue_id"]
    bound_eng, bound_bucket = make_engine(store, hq)
    ingress = store.append(SID, "message.appended", {"role": "user"})
    bound_bucket.active_run_ingress_event_seq = int(ingress.seq)
    md = {
        "human_turn_queue_id": claimed["queue_id"],
        "ingress_channel": "web",
        "ingress_entry": "web",
    }
    gen = "gen-%d" % status
    fact = record_fact(bound_eng, SID, gen, status, md)
    assert fact["persisted"] is True and fact["auto_recoverable"] is True, (status, fact)
    first = record_handoff(bound_eng, SID, gen, status, md)
    assert first is not None and first["recorded"] is True, (status, first)
    # 权威值来自事实：物理尝试数 3（有界重试次数 2 由 D 入参另记）。
    assert first["handoff"]["provider_attempts"] == 3
    assert first["handoff"]["fact_source"] == "engine:overload.exhausted"
    again = record_handoff(bound_eng, SID, gen, status, md)
    assert again["recorded"] is False and again.get("duplicate") is True
receipt["checks"]["bound_429_503_529_recorded_and_idempotent"] = True

# V12-B6：绑定路径登记的过载账本条目只观测/绑定（唯一可派发项 = run.yield_handoff 接续项）。
observed_rows = oh.promote_due_handoffs(hq, event_store=store, now=clock.t)
assert observed_rows and all(row["decision"] == "observe" for row in observed_rows), observed_rows
for it in hq.snapshot_items():
    if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN:
        assert it["handoff_observation_only"] is True
        assert it["status"] == "handoff_pending"
assert hq.dispatch_claim(SID, claimed_by="server-fallback") is None
assert hq.dispatchable_overload_handoffs(SID) == []
receipt["checks"]["bound_entries_observed_and_never_dispatchable"] = True

# 未绑定 / 无 queue_id：D 不登记、不造绑定、不造条目（普通直接发送）。
unbound, _ = make_engine(store, None)
assert record_handoff(unbound, SID, "gen-unbound", 529, {"human_turn_queue_id": "q-x"}) is None
before = len([it for it in hq.snapshot_items() if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN])
direct_eng, _ = make_engine(store, hq)
assert record_handoff(
    direct_eng, SID, "gen-direct", 529, {"ingress_channel": "web", "ingress_entry": "web"}
) is None
after = len([it for it in hq.snapshot_items() if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN])
assert before == after
receipt["checks"]["d_never_forges_binding_for_direct_send"] = True

# 直接发送入口（B 真实 web + D 真实权威事实）：观察 → D 写事实 → tick 建立 → 重启再判据
# → 仅 server-fallback 可领。
SID2 = "sess-joint-direct"
store.append(SID2, "session.created", {})
obs = oh.observe_direct_turn(hq, session_id=SID2, event_store=store, now=clock.t, model="minimax/M4")
assert obs["observed"] is True
for etype in ("tool.execution.declared", "tool.execution.started"):
    store.append(SID2, etype, {"execution_id": "ex-1", "round": 1})
store.append(SID2, "tool.execution.finished", {"execution_id": "ex-1", "result_state_sha256": "sha"})
store.append(SID2, "tool.execution.receipt_committed", {"execution_id": "ex-1", "result_state_sha256": "sha"})
direct2, bucket2 = make_engine(store, hq)
ingress2 = store.append(SID2, "message.appended", {"role": "user"})
bucket2.active_run_ingress_event_seq = int(ingress2.seq)
md2 = {"ingress_channel": "web", "ingress_entry": "web"}
fact2 = record_fact(direct2, SID2, "gen-direct-1", 529, md2)
assert fact2["persisted"] is True and fact2["auto_recoverable"] is True, fact2
assert record_handoff(direct2, SID2, "gen-direct-1", 529, md2) is None  # 直接发送 D 不登记
store.append(SID2, "llm.interrupted", {
    "reason": "llm_error", "error_digest": "529 minimax HTTP 529: Overloaded",
    "partial_chars": 0, "tool_call_draft_count": 0,
})
store.append(SID2, "run.end", {
    "run_generation": "gen-direct-1", "reason": "llm_error", "model_used": "minimax/M4",
    "rounds": 47, "run_incomplete": True,
})
clock.t += 10
rows = oh.establish_direct_handoffs(hq, event_store=store, now=clock.t)
# V12-B6（D8 §4.2）：直接入口不再建立第二个可派发交接项；权威事实成立 → 观察项终态过期。
assert rows and rows[0]["decision"] == "expire" and rows[0]["applied"] is True, rows
assert not [
    it for it in hq.snapshot_items()
    if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN and it.get("session_id") == SID2
]
obs2 = next(
    it for it in hq.snapshot_items()
    if it.get("origin") == "overload_direct_observation" and it.get("session_id") == SID2
)
assert obs2["status"] == "expired"
receipt["checks"]["direct_entry_never_creates_second_dispatchable_item"] = True

restarted = HumanTurnQueue(BASE / "queue")
assert oh.establish_direct_handoffs(restarted, event_store=store, now=clock.t + 5) == []
receipt["checks"]["restart_rederives_from_durable_facts_without_duplicate"] = True

clock.t += oh.BACKOFF_BASE_S + 10
assert oh.promote_due_handoffs(restarted, event_store=store, now=clock.t) == []
assert restarted.dispatch_claim(SID2, claimed_by="web") is None
assert restarted.dispatch_claim(SID2, claimed_by="server-fallback") is None
receipt["checks"]["overload_entries_are_never_dispatchable"] = True

# 未结算副作用（建立之后出现）→ 到期判据 HOLD，不重放。
SID3 = "sess-joint-unsettled"
store.append(SID3, "session.created", {})
clock.t += 100
oh.observe_direct_turn(restarted, session_id=SID3, event_store=store, now=clock.t)
direct3, bucket3 = make_engine(store, hq)
ingress3 = store.append(SID3, "message.appended", {"role": "user"})
bucket3.active_run_ingress_event_seq = int(ingress3.seq)
fact3 = record_fact(direct3, SID3, "gen-u1", 503, md2)
assert fact3["persisted"] is True and fact3["auto_recoverable"] is True, fact3
store.append(SID3, "run.end", {
    "run_generation": "gen-u1", "reason": "llm_error", "model_used": "minimax/M4",
    "rounds": 3, "run_incomplete": True,
})
clock.t += 10
rows3 = oh.establish_direct_handoffs(restarted, event_store=store, now=clock.t)
assert any(
    row["session_id"] == SID3 and row["decision"] == "expire" for row in rows3
), rows3
store.append(SID3, "tool.execution.declared", {"execution_id": "ex-open", "round": 2})
store.append(SID3, "tool.execution.started", {"execution_id": "ex-open", "round": 2})
clock.t += oh.BACKOFF_BASE_S + 10
assert oh.promote_due_handoffs(restarted, event_store=store, now=clock.t) == []
assert restarted.dispatch_claim(SID3, claimed_by="server-fallback") is None
receipt["checks"]["unsettled_side_effects_never_replayed"] = True

# 权威事实判定不可自动恢复（无可信 ingress 通道）→ 直接入口不得建立（机械判据不顶替）。
SID4 = "sess-joint-not-recoverable"
store.append(SID4, "session.created", {})
clock.t += 10
oh.observe_direct_turn(restarted, session_id=SID4, event_store=store, now=clock.t)
direct4, bucket4 = make_engine(store, hq)
ingress4 = store.append(SID4, "message.appended", {"role": "user"})
bucket4.active_run_ingress_event_seq = int(ingress4.seq)
fact4 = record_fact(direct4, SID4, "gen-nr", 529, {})
assert fact4["persisted"] is True and fact4["auto_recoverable"] is False, fact4
store.append(SID4, "llm.interrupted", {
    "reason": "llm_error", "error_digest": "529 minimax HTTP 529: Overloaded",
    "partial_chars": 0, "tool_call_draft_count": 0,
})
store.append(SID4, "run.end", {
    "run_generation": "gen-nr", "reason": "llm_error", "model_used": "minimax/M4",
    "rounds": 3, "run_incomplete": True,
})
rows4 = oh.establish_direct_handoffs(restarted, event_store=store, now=clock.t)
assert all(
    row["decision"] != "establish" for row in rows4 if row["session_id"] == SID4
), rows4
assert not [
    it for it in restarted.snapshot_items()
    if it.get("origin") == oh.OVERLOAD_HANDOFF_ORIGIN and it.get("session_id") == SID4
]
receipt["checks"]["non_recoverable_fact_never_establishes"] = True

print("JOINT_RECEIPT " + json.dumps(receipt, ensure_ascii=False))
'''


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_joint_d_real_source_with_b_real_web(tmp_path):
    d_src = _D_WORKTREE / "src" / "llm_loop"
    if not (d_src / "core" / "loop" / "engine.py").is_file():
        pytest.skip(f"D 真实源码不在场（{d_src}）：联合验证不以替身冒充")
    overlay = tmp_path / "src" / "llm_loop"
    shutil.copytree(
        d_src,
        overlay,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "static"),
    )
    provenance = {}
    for rel in _D_PROVENANCE_FILES:
        provenance[f"D:{rel}"] = _sha256(d_src / rel)
    for name in _B_WEB_FILES:
        src = _B_WORKTREE / "src" / "llm_loop" / "web" / name
        shutil.copy2(src, overlay / "web" / name)
        provenance[f"B:web/{name}"] = _sha256(src)
    for name in _B_MEMORY_FILES:
        src = _B_WORKTREE / "src" / "llm_loop" / "memory" / name
        shutil.copy2(src, overlay / "memory" / name)
        provenance[f"B:memory/{name}"] = _sha256(src)
    for name in _B_CORE_LOOP_FILES:
        src = _B_WORKTREE / "src" / "llm_loop" / "core" / "loop" / name
        shutil.copy2(src, overlay / "core" / "loop" / name)
        provenance[f"B:core/loop/{name}"] = _sha256(src)
    assert "_record_overload_exhaustion_handoff" in (overlay / "core" / "loop" / "engine.py").read_text(
        encoding="utf-8"
    )
    assert "establish_direct_handoffs" in (overlay / "web" / "overload_handoff.py").read_text(
        encoding="utf-8"
    )

    inner = tmp_path / "joint_inner.py"
    inner.write_text(_INNER, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(tmp_path / "src")
    env.pop("PYTHONHASHSEED", None)
    proc = subprocess.run(
        [sys.executable, str(inner), str(tmp_path / "data")],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout[-4000:]}\nstderr={proc.stderr[-4000:]}"
    line = next(
        (row for row in proc.stdout.splitlines() if row.startswith("JOINT_RECEIPT ")), ""
    )
    assert line, proc.stdout[-4000:]
    receipt = json.loads(line.split("JOINT_RECEIPT ", 1)[1])
    checks = receipt["checks"]
    for key in (
        "d_factory_accepts_overload_handoff_queue",
        "d_engine_has_exhaustion_recorder",
        "bound_429_503_529_recorded_and_idempotent",
        "bound_entries_observed_and_never_dispatchable",
        "d_never_forges_binding_for_direct_send",
        "direct_entry_never_creates_second_dispatchable_item",
        "restart_rederives_from_durable_facts_without_duplicate",
        "overload_entries_are_never_dispatchable",
        "unsettled_side_effects_never_replayed",
        "non_recoverable_fact_never_establishes",
    ):
        assert checks.get(key) is True, (key, checks)
    print("JOINT_PROVENANCE " + json.dumps(provenance, ensure_ascii=False))


def test_d4_joint_contract_xfail_becomes_xpass(tmp_path):
    """复用 D4 正式联合契约测试：直接入口改造后 xfail 必须真实变绿（XPASS），不删断言。

    组合树 = D 真实 src/llm_loop 全量（含 D 未提交 diff）+ B 真实 web 覆盖；D 的 worktree
    与 lane 不被写入。D 树或契约测试不在场时如实 skip（不以替身冒充）。
    """
    d_src = _D_WORKTREE / "src" / "llm_loop"
    contract = (
        _D_WORKTREE / "tests" / "unit" / "test_longrun_overload_exhausted_joint_contract.py"
    )
    if not (d_src / "core" / "loop" / "engine.py").is_file() or not contract.is_file():
        pytest.skip(f"D 真实源码/联合契约测试不在场（{d_src}）：联合验证不以替身冒充")
    overlay = tmp_path / "src" / "llm_loop"
    shutil.copytree(
        d_src,
        overlay,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "static"),
    )
    for name in _B_WEB_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "web" / name, overlay / "web" / name)
    for name in _B_MEMORY_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "memory" / name, overlay / "memory" / name)
    for name in _B_CORE_LOOP_FILES:
        shutil.copy2(
            _B_WORKTREE / "src" / "llm_loop" / "core" / "loop" / name,
            overlay / "core" / "loop" / name,
        )
    tests_dir = tmp_path / "tests" / "unit"
    tests_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(contract, tests_dir / contract.name)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(tmp_path / "src")
    env.pop("PYTHONHASHSEED", None)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(tests_dir / contract.name),
            "-q",
            "-p",
            "no:cacheprovider",
            "-rX",
            "--tb=short",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-6000:]
    # B 侧探针必须真实执行（不 skip），且原 xfail 用例转为 XPASS（断言未删）。
    assert "skipped" not in out, out[-4000:]
    assert "test_real_b_direct_establish_requires_authoritative_fact" in out, out[-4000:]
    assert "XPASS" in out, out[-4000:]
    assert "xfailed" not in out and "XFAIL" not in out, out[-4000:]
    print("D4_CONTRACT_TAIL " + out[-1500:])
