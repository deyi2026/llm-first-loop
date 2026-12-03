"""P0 轻量主统筹真实路径验收（SA-LIGHT-COORDINATOR-P0-LIVE-WIRING-20261126）.

与 test_light_coordinator.py（函数级+测试替身）互补：本文件走真实链路——
真实 HTTP（TestClient→coordinator router）→ 真实 HumanTurnQueue（enqueue_once
原子幂等）→ 真实 QueueServerFallback Worker（claim→Runner.start→terminal
权威回写）→ derive_job_receipt 队列事实派生 → resume_on_job 精确绑定核验。
无手工 mark_terminal、无自造 job dict——Job 回执全部派生自队列权威事实。
"""

from __future__ import annotations

import hashlib
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_loop.web import _build_hq, build_app
from llm_loop.web.coordinator_light import derive_job_receipt, resume_on_job
from llm_loop.web.human_turn_queue import HumanTurnQueue
from llm_loop.web.queue_recovery import QueueServerFallback

_TOKEN = "live-coordinator-token-0f2c"
_SIDS = [f"sess-live-{i:02d}" for i in range(8)]


class _LiveRunner:
    """真实 Worker 执行替身：runner.start 由 QueueServerFallback._execute_claimed
    调用（与生产同链路），terminal_callback 由 start 内真实触发——不做任何
    手工 mark_terminal。"""

    def __init__(self, *, fail_sids=()):
        self.enabled = True
        self.fail_sids = set(fail_sids)
        self.starts: list[tuple[str, str]] = []

    def get_handle(self, sid):
        return None

    def is_running(self, sid):
        return False

    def is_sync_active(self, sid):
        return False

    def start(self, sid, message, **kwargs):
        self.starts.append((sid, message))
        if sid in self.fail_sids:
            return None, None
        cb = kwargs.get("terminal_callback")
        if cb is not None:
            cb("completed", None)
        return SimpleNamespace(session_id=sid), None


def _live_app(engine, runner, tmp_path: Path) -> tuple[TestClient, HumanTurnQueue, QueueServerFallback]:
    """生产同构装配：队列单例预置进 app.state（_build_hq）+ fallback（不 start，
    测试显式 tick_once 驱动真实 Worker 路径）。Settings 为 frozen dataclass——
    用 dataclasses.replace 产出带双开关的新实例后整体替换。"""
    import dataclasses

    engine.settings = dataclasses.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    engine.workspace_root = str(tmp_path / "ws_live")
    engine.runner = runner
    app = build_app(engine=engine)
    hq = _build_hq(engine, engine.settings)
    key = str(Path(str(engine.settings.data_dir)).expanduser().resolve())
    app.state.human_turn_queues = {key: hq}
    fb = QueueServerFallback(engine, hq, tick_s=3600.0, min_age_s=0.0)
    return TestClient(app), hq, fb


def _card(i: int, sid: str, sha: str) -> dict:
    return {
        "operation_id": f"live-op-{i:02d}",
        "target_session": sid,
        "task": f"echo-marker-{i:02d}",
        "candidate_sha256": sha,
        "artifact_sha256": sha,
        "owner_session": sid,
    }


def test_live_http_dispatch_worker_terminal_and_receipt(tmp_path, build_test_engine) -> None:
    """真实纵切：HTTP dispatch → queue 原子入队 → fallback Worker 执行 →
    权威终态回写 → 队列事实派生 receipt → resume_on_job 精确绑定 PASS."""
    engine, _ = build_test_engine([{"content": "unused"}])
    sha = "a" * 64
    client, hq, fb = _live_app(engine, _LiveRunner(), tmp_path)
    sid = engine.session.create()

    r = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={"operation_id": "live-op-00", "target_session": sid, "payload": _card(0, sid, sha)},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["queued"] is True and body["duplicate"] is False
    qid = body["queue_id"]

    # 真实 Worker（QueueServerFallback._execute_claimed→runner.start→terminal
    # 权威回写）——测试只驱动 tick，不手工 mark_terminal
    assert fb.tick_once() == 1
    item = next(i for i in hq.snapshot_items() if i["queue_id"] == qid)
    assert item["status"] == "completed"
    assert item["claimed_by"] == "server-fallback"

    # receipt 从队列权威事实派生（非自造 dict）
    r2 = client.get(
        f"/api/v1/coordinator/light/job/{qid}", headers={"X-Coordinator-Token": _TOKEN}
    )
    assert r2.status_code == 200
    job = r2.json()["job_record"]
    assert job["authority"] == "queue_terminal" and job["queue_exit_semantics"] == 0
    assert job["queue_status"] == "completed"
    assert job["payload_declared"]["candidate_sha256"] == sha  # 派工声明绑定（非权威凭证）

    # SA-LIVE-RECEIPT-AUTHORITY 边界①：队列终态投影≠真实 Job/CI 凭证——
    # resume 拒绝唤醒（只回队列状态），接续须等真实 authority="job_authority"
    # 记录（CI continuation 保持 501 not_implemented 直到真正接权威）。
    outcome = resume_on_job(
        job, expected_sha256=sha, poke=lambda s: True, require_binding=True
    )
    assert outcome.get("poked") is False and outcome.get("verified") is False
    assert "authority" in str(outcome.get("reason"))
    # SHA 不匹配的真实 Job 记录 → 同样拒绝接续（对照：authority 门槛通过后
    # 才轮到 SHA 核验）
    real_job = {
        "authority": "job_authority",
        "owner_session": "sess-x",
        "exit_code": 0,
        "artifact_sha256": sha,
    }
    bad = resume_on_job(
        real_job, expected_sha256="b" * 64, poke=lambda s: True, require_binding=True
    )
    assert bad.get("poked") is False


def test_live_access_fail_closed(tmp_path, build_test_engine) -> None:
    """双开关 fail-closed：未配 token / 错 token / role disabled → 一律拒绝."""
    engine, _ = build_test_engine([{"content": "unused"}])
    import dataclasses

    engine.settings = dataclasses.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    app = build_app(engine=engine)
    client = TestClient(app)
    body = {"operation_id": "x1", "target_session": engine.session.create(), "payload": {}}

    # 错 token → 401
    r = client.post("/api/v1/coordinator/light/dispatch", json=body,
                    headers={"X-Coordinator-Token": "wrong"})
    assert r.status_code == 401, r.text
    # 无 token → 401
    r = client.post("/api/v1/coordinator/light/dispatch", json=body)
    assert r.status_code == 401

    # role/token 未配置（默认 disabled）→ 403：另一 engine 装配
    engine2, _ = build_test_engine([{"content": "unused"}])
    client2 = TestClient(build_app(engine=engine2))
    body2 = {"operation_id": "x2", "target_session": engine2.session.create(), "payload": {}}
    r = client2.post("/api/v1/coordinator/light/dispatch", json=body2,
                     headers={"X-Coordinator-Token": _TOKEN})
    assert r.status_code == 403

    # No registered wait: no continuation and no caller-supplied result authority.
    r = client.post("/api/v1/coordinator/light/ci-continue", json={"queue_id": "unknown"},
                    headers={"X-Coordinator-Token": _TOKEN})
    assert r.status_code == 200 and r.json()["state"] == "not_pending"


def test_live_idempotent_duplicate_and_conflict(tmp_path, build_test_engine) -> None:
    """同键幂等（HTTP 面）：同 operation_id 同载荷=duplicate 同 queue_id；
    异载荷=409 conflict 不覆盖."""
    engine, _ = build_test_engine([{"content": "unused"}])
    client, hq, _ = _live_app(engine, _LiveRunner(), tmp_path)
    sid = engine.session.create()
    headers = {"X-Coordinator-Token": _TOKEN}
    card = {"operation_id": "idem-1", "target_session": sid,
            "payload": {"task": "t1", "candidate_sha256": "c" * 64}}

    r1 = client.post("/api/v1/coordinator/light/dispatch", json=card, headers=headers)
    assert r1.status_code == 200 and r1.json()["duplicate"] is False
    qid = r1.json()["queue_id"]
    r2 = client.post("/api/v1/coordinator/light/dispatch", json=card, headers=headers)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r2.json()["queue_id"] == qid  # 不重复入队
    entries = [i for i in hq.snapshot_items() if i.get("origin_operation_id") == "idem-1"]
    assert len(entries) == 1  # 队列权威恰一条目

    card_bad = {"operation_id": "idem-1", "target_session": sid,
                "payload": {"task": "t1-different", "candidate_sha256": "d" * 64}}
    r3 = client.post("/api/v1/coordinator/light/dispatch", json=card_bad, headers=headers)
    assert r3.status_code == 409 and r3.json()["conflict"] is True


def test_live_multi_instance_snapshot_fresh_restart_and_parallel(tmp_path, build_test_engine) -> None:
    """多实例/重启/并行：A 实例 enqueue_once → HTTP 侧单例 snapshot 立即可见
    （fresh reload）；重启新实例恢复；8 卡并行 Worker 执行无串线."""
    engine, _ = build_test_engine([{"content": "unused"}])
    runner = _LiveRunner()
    client, hq, fb = _live_app(engine, runner, tmp_path)
    sids = [engine.session.create() for _ in range(8)]
    headers = {"X-Coordinator-Token": _TOKEN}

    # 多实例新鲜度：独立实例入队，HTTP 侧单例快照立即可见（不重启不重建）
    other = HumanTurnQueue(
        Path(str(engine.settings.data_dir)), workspace_scope=str(engine.workspace_root)
    )
    outcome = other.enqueue_once(sids[0], "跨实例可见性探针", origin="probe", origin_operation_id="probe-1")
    assert outcome["duplicate"] is False
    visible = [i for i in hq.snapshot_items() if i.get("origin_operation_id") == "probe-1"]
    assert len(visible) == 1  # 旧实现（仅内存锁）在此处为空——fresh reload 修复点

    # 8 卡并行派工（HTTP 面）→ 一次 tick 全部真实执行 → 回执无串线
    qids: dict[str, str] = {}
    for i, sid in enumerate(sids):
        r = client.post(
            "/api/v1/coordinator/light/dispatch",
            json={"operation_id": f"par-{i:02d}", "target_session": sid,
                  "payload": _card(i, sid, f"{i:064x}")},
            headers=headers,
        )
        assert r.status_code == 200, r.text
        qids[f"par-{i:02d}"] = r.json()["queue_id"]

    # 重启语义：新实例重载后全部条目仍在（durable）
    hq_restarted = HumanTurnQueue(
        Path(str(engine.settings.data_dir)), workspace_scope=str(engine.workspace_root)
    )
    assert len(hq_restarted.snapshot_items()) >= 8

    assert fb.tick_once() == 8  # 8 目标各派发队首（probe-1 占 sids[0] 名额）
    assert fb.tick_once() == 1  # 第二轮：sids[0] 剩余的 par-00 依严格 FIFO 补发
    for i, sid in enumerate(sids):
        op = f"par-{i:02d}"
        item = next(
            it for it in hq_restarted.snapshot_items()
            if it.get("origin_operation_id") == op
        )
        assert item["status"] == "completed" and item["session_id"] == sid
        job = derive_job_receipt(hq_restarted, item["queue_id"])["job_record"]
        assert job["queue_exit_semantics"] == 0
        assert job["payload_declared"]["candidate_sha256"] == f"{i:064x}"  # 无串线：每回执绑定各自 SHA
        assert job["payload_declared"]["owner_session"] == sid


def test_live_enqueue_once_atomic_under_threads(tmp_path) -> None:
    """enqueue_once 并发原子：16 线程同键（同载荷）恰一条目；异载荷恰一冲突."""
    data = tmp_path / "data"
    q = HumanTurnQueue(data, workspace_scope="/ws/live")
    barrier = threading.Barrier(16)
    results: list[dict] = []

    def _worker(i: int) -> None:
        barrier.wait()
        results.append(q.enqueue_once("sid-atomic", "same-payload", origin="probe", origin_operation_id="atomic-1"))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fresh = [r for r in results if not r["duplicate"] and not r["conflict"]]
    assert len(fresh) == 1  # 全局恰一条目
    dup = [r for r in results if r["duplicate"]]
    assert len(dup) == 15  # 其余同载荷=幂等 duplicate（不重复入队）
    # 异载荷同键 → conflict（拒绝覆盖，既有条目原样保留）
    conflict = q.enqueue_once("sid-atomic", "different-payload", origin="probe", origin_operation_id="atomic-1")
    assert conflict["conflict"] is True and conflict["item"]["message"] == "same-payload"
    entries = [i for i in HumanTurnQueue(data).snapshot_items() if i.get("origin_operation_id") == "atomic-1"]
    assert len(entries) == 1


def test_live_resume_job_real_registry_authority(tmp_path, build_test_engine) -> None:
    """真实 JobRegistry 权威接续纵切（SA-LIVE-RECEIPT-AUTHORITY 主链条）.

    真实 Job（registry.create 真进程）→completed→/resume-job：派工卡
    candidate 对照 + owner-scoped registry snapshot + exit0 → 唤醒 owner；
    未终态只回状态；伪造 candidate 409 拒绝（不唤醒）。
    """
    import os as _os

    from llm_loop.tools.builtin.job_registry import JobRegistry

    engine, _ = build_test_engine([{"content": "unused"}])
    ws = tmp_path / "ws_root"
    ws.mkdir()

    import dataclasses as _dc

    engine.settings = _dc.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    engine.workspace_root = str(ws)
    app = build_app(engine=engine)

    class _FB:  # 生产同构装配：poke_session 返回真实 accepted 事实
        def poke_session(self, sid: str) -> bool:
            return True

    app.state.queue_server_fallback = _FB()
    client = TestClient(app)
    sid = engine.session.create()
    sha = hashlib.sha256(b"artifact-candidate").hexdigest()

    enq = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={
            "operation_id": "op-jobauth",
            "target_session": sid,
            "payload": {
                "owner_session": sid,
                "goal_id": "GOAL-J",
                "candidate_sha256": sha,
                "bound_run_generation": "run-live-1",
                "message": "job 权威接续验证卡",
            },
        },
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert enq.status_code == 200 and enq.json()["accepted"] is True
    qid = enq.json()["queue_id"]
    _accept_test_claim(client, sid, qid, "run-live-1")

    # 真实 Job：registry.create 真进程（wait 立即 0 → watcher 置 completed/exit0）；
    # origin_run_generation 以 contextvar 盖章=run-live-1（与派工卡声明匹配）
    registry = JobRegistry.instance()
    import io as _io

    from llm_loop.core.run_context import current_run_generation as _crun

    _gen_token = _crun.set("run-live-1")
    proc = SimpleNamespace(
        pid=_os.getpid(),
        wait=lambda: 0,
        stdout=_io.StringIO(),
        stderr=_io.StringIO(),
    )
    job_id = registry.create(
        proc,
        "echo authority-wiring",
        session_id=sid,
        workspace_root=str(ws),
        executor="execute_command",
        origin_operation_id="op-jobauth",
    )
    _crun.reset(_gen_token)
    # watcher 由 execute 层负责启动（create 只注册）——测试走同一真实路径
    import threading as _threading

    _threading.Thread(
        target=registry._watch_completion, args=(job_id,), daemon=True
    ).start()
    import time as _time

    deadline = _time.time() + 5.0
    while _time.time() < deadline:
        snap = registry.snapshot(job_id, session_id=sid)
        if isinstance(snap, dict) and snap.get("state") in {"completed", "failed"}:
            break
        _time.sleep(0.02)
    assert snap is not None and snap.get("state") == "completed" and snap.get("exit_code") == 0

    # 未终态拒绝路径先证：伪造另一 job_id（registry 无此 id）→ 404 不唤醒
    miss = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": "job-nonexistent", "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert miss.status_code == 404

    # 真实接续：candidate 对照 + exit0 → resumed
    ok = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["ok"] is True and body.get("poked") is True
    assert body.get("verified") is True  # authority 门槛在 resume_on_job 内核验

    # 伪造 candidate（≠派工声明）→ 409 拒绝不唤醒
    bad = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": "f" * 64},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert bad.status_code == 409

    # SA-PR145-EXACT-JOB-BINDING 幂等：同 job 二次接续 → duplicate 不重放
    dup = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert dup.status_code == 200
    dup_body = dup.json()
    assert dup_body.get("duplicate") is True and dup_body.get("resumed") is False


def test_live_resume_job_rejects_stale_or_unbound_jobs(tmp_path, build_test_engine) -> None:
    """主筹隔离负测实证三路径收口：同 owner/scope 旧代次 Job、缺 workspace_root、
    缺 session_id 一律拒绝（不同 owner 任意旧成功 Job 不可冒认当前候选）."""
    import io as _io
    import os as _os
    import time as _time
    from types import SimpleNamespace

    from llm_loop.core.run_context import current_run_generation as _crun
    from llm_loop.tools.builtin.job_registry import JobRegistry

    engine, _ = build_test_engine([{"content": "unused"}])
    ws = tmp_path / "ws_root"
    ws.mkdir()
    import dataclasses as _dc

    engine.settings = _dc.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    engine.workspace_root = str(ws)
    app = build_app(engine=engine)

    class _FB:
        def poke_session(self, sid: str) -> bool:
            return True

    app.state.queue_server_fallback = _FB()
    client = TestClient(app)
    sid = engine.session.create()
    sha = "a" * 64

    enq = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={
            "operation_id": "op-stale",
            "target_session": sid,
            "payload": {
                "owner_session": sid,
                "goal_id": "GOAL-J",
                "candidate_sha256": sha,
                "bound_run_generation": "run-new",
                "message": "旧代次拒绝验证卡",
            },
        },
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert enq.status_code == 200
    qid = enq.json()["queue_id"]
    _accept_test_claim(client, sid, qid, "run-new")

    registry = JobRegistry.instance()

    def _mk_job(run_gen: str, *, session_id: str = sid, workspace_root: str = str(ws)):
        tok = _crun.set(run_gen)
        try:
            return registry.create(
                SimpleNamespace(pid=_os.getpid(), wait=lambda: 0, stdout=_io.StringIO(), stderr=_io.StringIO()),
                "echo stale-probe",
                session_id=session_id,
                workspace_root=workspace_root,
                executor="execute_command",
            )
        finally:
            _crun.reset(tok)

    old_job = _mk_job("run-old")
    _thread_probe = __import__("threading").Thread(
        target=registry._watch_completion, args=(old_job,), daemon=True
    )
    _thread_probe.start()
    deadline = _time.time() + 5.0
    while _time.time() < deadline:
        snap = registry.snapshot(old_job, session_id=sid)
        if isinstance(snap, dict) and snap.get("state") in {"completed", "failed"}:
            break
        _time.sleep(0.02)
    assert snap is not None and snap.get("state") == "completed"

    # ① 同 owner/scope 旧代次 Job → 409 generation mismatch（不唤醒）
    stale = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": old_job, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert stale.status_code == 409
    assert "generation mismatch" in stale.text

    # ② job 缺 workspace_root → 归属不明拒绝（404/409，不唤醒）
    noscope_job = _mk_job("run-new", workspace_root="")
    noscope = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": noscope_job, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert noscope.status_code in (404, 409)
    assert "workspace" in noscope.text

    # ③ job 缺 session_id → owner 绑定缺失拒绝（不回退派工声明）
    nosess_job = _mk_job("run-new", session_id="")
    nosess = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": nosess_job, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert nosess.status_code in (404, 409)
    assert "session_id" in nosess.text

    # ④ 已接续其他 Job 的卡片 → 409 一卡一 Job（先接续匹配代次的真 Job）
    from llm_loop.core.run_context import current_run_generation as _cr2

    tok2 = _cr2.set("run-new")
    good_job = registry.create(
        SimpleNamespace(pid=_os.getpid(), wait=lambda: 0, stdout=_io.StringIO(), stderr=_io.StringIO()),
        "echo stale-probe-good",
        session_id=sid,
        workspace_root=str(ws),
        executor="execute_command",
        origin_operation_id="op-stale",
    )
    _cr2.reset(tok2)
    _tg = __import__("threading").Thread(
        target=registry._watch_completion, args=(good_job,), daemon=True
    )
    _tg.start()
    deadline = _time.time() + 5.0
    while _time.time() < deadline:
        gsnap = registry.snapshot(good_job, session_id=sid)
        if isinstance(gsnap, dict) and gsnap.get("state") in {"completed", "failed"}:
            break
        _time.sleep(0.02)
    ok = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": good_job, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert ok.status_code == 200 and ok.json().get("poked") is True
    other = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": old_job, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert other.status_code == 409 and (
        "已接续其他" in other.text or "mismatch" in other.text
    )  # stale Job：代次/operation 任一守卫先拒均合法（幂等面在其后）


def test_live_resume_job_real_subprocess_end_to_end(tmp_path, build_test_engine) -> None:
    """真正 subprocess 纵切：Popen 真进程经 registry 监听置 completed →
    resume-job 端点唤醒（替换 SimpleNamespace 假 proc，可宣称真实进程执行）."""
    import hashlib as _hl
    import subprocess as _sp
    import time as _time

    from llm_loop.core.run_context import current_run_generation as _crun
    from llm_loop.tools.builtin.job_registry import JobRegistry

    engine, _ = build_test_engine([{"content": "unused"}])
    ws = tmp_path / "ws_root"
    ws.mkdir()
    import dataclasses as _dc

    engine.settings = _dc.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    engine.workspace_root = str(ws)
    app = build_app(engine=engine)

    class _FB:
        def poke_session(self, sid: str) -> bool:
            return True

    app.state.queue_server_fallback = _FB()
    client = TestClient(app)
    sid = engine.session.create()
    sha = _hl.sha256(b"real-subprocess-candidate").hexdigest()

    enq = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={
            "operation_id": "op-subproc",
            "target_session": sid,
            "payload": {
                "owner_session": sid,
                "goal_id": "GOAL-J",
                "candidate_sha256": sha,
                "bound_run_generation": "run-sub",
                "message": "真进程接续验证卡",
            },
        },
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert enq.status_code == 200
    qid = enq.json()["queue_id"]
    _accept_test_claim(client, sid, qid, "run-sub")

    registry = JobRegistry.instance()
    real_proc = _sp.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.2)"],
        stdout=_sp.PIPE,
        stderr=_sp.PIPE,
    )
    tok = _crun.set("run-sub")
    job_id = registry.create(
        real_proc,
        "python -c sleep",
        session_id=sid,
        workspace_root=str(ws),
        executor="execute_command",
        origin_operation_id="op-subproc",
    )
    _crun.reset(tok)
    import threading as _threading

    _threading.Thread(target=registry._watch_completion, args=(job_id,), daemon=True).start()
    deadline = _time.time() + 10.0
    while _time.time() < deadline:
        snap = registry.snapshot(job_id, session_id=sid)
        if isinstance(snap, dict) and snap.get("state") in {"completed", "failed"}:
            break
        _time.sleep(0.05)
    assert snap is not None and snap.get("state") == "completed" and snap.get("exit_code") == 0

    ok = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json().get("poked") is True


# ---------------------------------------------------------------------------
# SA-PR145-FINAL-ATOMIC-RESUME 三例 P1 负测（主筹 2026-11-27 11:41 隔离测试
# 实失败三例的收口固化）：①无关联 Job 冒认；②并发双唤醒；③cards 写失败
# 重放。真实 _resume_job_from_registry 路径 + 临时目录 + 内存 poke 计数，
# 零生产副作用。
# ---------------------------------------------------------------------------


class _CountingFallback:
    """poke 计数替身（真实 accepted 事实口径：返回 True 计数一次）."""

    def __init__(self) -> None:
        self.wake: list[str] = []
        self._lock = threading.Lock()

    def poke_session(self, sid: str) -> bool:
        with self._lock:
            self.wake.append(sid)
        return True


def _atomic_resume_harness(tmp_path, build_test_engine, *, operation_id: str):
    """公共 harness：engine+token+真实 fallback 计数 + 派工卡（含
    bound_run_generation）→ 返回 (client, engine, sid, sha, qid, fb)."""
    engine, _ = build_test_engine([{"content": "unused"}])
    ws = tmp_path / "ws_root"
    ws.mkdir()
    import dataclasses as _dc

    engine.settings = _dc.replace(
        engine.settings,
        coordinator_light_role="orchestrator",
        coordinator_light_token=_TOKEN,
    )
    engine.workspace_root = str(ws)
    app = build_app(engine=engine)
    fb = _CountingFallback()
    app.state.queue_server_fallback = fb
    client = TestClient(app)
    sid = engine.session.create()
    sha = hashlib.sha256(b"artifact-candidate").hexdigest()
    enq = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={
            "operation_id": operation_id,
            "target_session": sid,
            "payload": {
                "owner_session": sid,
                "goal_id": "GOAL-ATOMIC",
                "candidate_sha256": sha,
                "bound_run_generation": "run-atomic",
                "message": "原子接续验证卡",
            },
        },
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert enq.status_code == 200 and enq.json()["accepted"] is True
    _accept_test_claim(client, sid, enq.json()["queue_id"], "run-atomic")
    return client, engine, sid, sha, enq.json()["queue_id"], fb, ws


def _accept_test_claim(client, sid, qid, generation):
    """Unit fixture: mechanical queue claim and accepted-boundary fact, not payload."""
    queue = next(iter(cast(FastAPI, client.app).state.human_turn_queues.values()))
    claim = queue.dispatch_claim(sid, claimed_by="test-accepted-boundary")
    assert claim and claim["queue_id"] == qid
    assert queue.bind_claimed_run(claim, generation)
    return queue


def _completed_job(registry, sid: str, ws, *, operation_id: str, gen: str = "run-atomic") -> str:
    import io as _io
    import os as _os

    from llm_loop.core.run_context import current_run_generation as _crun

    token = _crun.set(gen)
    proc = SimpleNamespace(pid=_os.getpid(), wait=lambda: 0, stdout=_io.StringIO(), stderr=_io.StringIO())
    job_id = registry.create(
        proc,
        "echo atomic-resume",
        session_id=sid,
        workspace_root=str(ws),
        executor="execute_command",
        origin_operation_id=operation_id,
    )
    _crun.reset(token)
    import threading as _threading
    import time as _time

    _threading.Thread(target=registry._watch_completion, args=(job_id,), daemon=True).start()
    deadline = _time.time() + 5.0
    while _time.time() < deadline:
        snap = registry.snapshot(job_id, session_id=sid)
        if isinstance(snap, dict) and snap.get("state") in {"completed", "failed"}:
            break
        _time.sleep(0.02)
    assert snap is not None and snap.get("state") == "completed" and snap.get("exit_code") == 0
    return job_id


def test_p1_unbound_job_cannot_claim_operation(tmp_path, build_test_engine) -> None:
    """P1-1：同 owner/scope/同 generation 但创建时未绑定 operation 的成功 Job
    → 409 operation binding mismatch，零唤醒（不可冒认）."""

    from llm_loop.tools.builtin.job_registry import JobRegistry

    client, engine, sid, sha, qid, fb, ws = _atomic_resume_harness(
        tmp_path, build_test_engine, operation_id="op-bound"
    )
    registry = JobRegistry.instance()
    # 无关联 Job：同 owner/scope/gen，但 create 不传 origin_operation_id
    unbound = _completed_job(registry, sid, ws, operation_id="")
    r = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": unbound, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r.status_code == 409 and "operation binding mismatch" in r.text
    before = len(fb.wake)  # dispatch 入队 poke 已计一次；拒绝不再增加
    # 关联 Job → 正常接续（对照：守卫不误伤）
    good = _completed_job(registry, sid, ws, operation_id="op-bound")
    r2 = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": good, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r2.status_code == 200 and r2.json().get("poked") is True
    assert len(fb.wake) == before + 1  # 仅对照接续新增一次


def test_p1_concurrent_resume_wakes_once(tmp_path, build_test_engine) -> None:
    """P1-2：并发两次同一接续请求（Barrier 同步）→ 恰一次唤醒、一次幂等拒绝
    （wake_count==1，原子标记单赢家）."""
    import threading as _threading

    from llm_loop.tools.builtin.job_registry import JobRegistry

    client, engine, sid, sha, qid, fb, ws = _atomic_resume_harness(
        tmp_path, build_test_engine, operation_id="op-conc"
    )
    job_id = _completed_job(JobRegistry.instance(), sid, ws, operation_id="op-conc")
    barrier = _threading.Barrier(2)
    results: list = []
    lock = threading.Lock()

    def _go() -> None:
        barrier.wait()
        r = client.post(
            "/api/v1/coordinator/light/resume-job",
            json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
            headers={"X-Coordinator-Token": _TOKEN},
        )
        with lock:
            results.append((r.status_code, r.json()))

    threads = [_threading.Thread(target=_go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    poked = [b for _, b in results if b.get("poked") is True]
    assert len(poked) == 1, f"并发双唤醒: {results}"
    before = len(fb.wake)
    r_after = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r_after.json().get("duplicate") is True
    assert len(fb.wake) == before  # 并发后重复请求零新增唤醒
    assert len(results) == 2
    # 非赢家必然 duplicate（原子幂等拒绝重放）
    dup = [b for _, b in results if b.get("poked") is not True]
    assert dup and (dup[0].get("duplicate") is True or dup[0].get("poked") is False)


def test_p1_cards_write_failure_never_replays(tmp_path, build_test_engine) -> None:
    """P1-3：cards 审计写失败（OSError）不影响接续事实（幂等权威在队列原子
    标记）；重复请求 duplicate 不重放（wake_count==1）；重启重载同样幂等."""

    import llm_loop.web.coordinator_light as _cl
    from llm_loop.tools.builtin.job_registry import JobRegistry

    client, engine, sid, sha, qid, fb, ws = _atomic_resume_harness(
        tmp_path, build_test_engine, operation_id="op-writefail"
    )
    job_id = _completed_job(JobRegistry.instance(), sid, ws, operation_id="op-writefail")

    orig = _cl._atomic_write_json

    def _boom(*a, **k):
        raise OSError("simulated disk full")

    _cl._atomic_write_json = _boom
    try:
        r1 = client.post(
            "/api/v1/coordinator/light/resume-job",
            json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
            headers={"X-Coordinator-Token": _TOKEN},
        )
        assert r1.status_code == 200 and r1.json().get("poked") is True
        wake_after_first = len(fb.wake)  # dispatch poke + 接续 poke
    finally:
        _cl._atomic_write_json = orig

    r2 = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r2.status_code == 200 and r2.json().get("duplicate") is True
    assert r2.json().get("poked") is False
    assert len(fb.wake) == wake_after_first  # 重复请求零新增唤醒

    # 重启恢复：新队列实例重载 → 异 Job conflict / 同 job duplicate 均不重放
    engine_settings_data = str(engine.settings.data_dir)
    q_restarted = HumanTurnQueue(engine_settings_data, workspace_scope=str(ws))
    m_same = q_restarted.mark_resumed_once(qid, job_id)
    assert m_same["duplicate"] is True and m_same.get("marked") is False
    m_other = q_restarted.mark_resumed_once(qid, "job-other")
    assert m_other.get("conflict") is True and m_other.get("marked") is False


def test_resume_poke_refusal_preserves_durable_continuation(tmp_path, build_test_engine) -> None:
    """Poke refusal cannot erase the already durable continuation or replay it."""

    from llm_loop.tools.builtin.job_registry import JobRegistry

    client, engine, sid, sha, qid, fb, ws = _atomic_resume_harness(
        tmp_path, build_test_engine, operation_id="op-retry"
    )
    job_id = _completed_job(JobRegistry.instance(), sid, ws, operation_id="op-retry")

    # A full/unavailable wake queue is not a failed durable enqueue.
    class _FailPoke:
        def poke_session(self, sid: str) -> bool:
            return False

    app_state = cast(FastAPI, client.app).state
    app_state.queue_server_fallback = _FailPoke()
    wake_before_bad = len(fb.wake)  # dispatch 入队 poke 历史；拒绝请求零新增
    r_bad = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r_bad.status_code == 200
    body_bad = r_bad.json()
    assert body_bad.get("poked") is False
    assert body_bad.get("duplicate") is not True  # 回滚后不得虚报 duplicate
    assert len(fb.wake) == wake_before_bad  # poke 失败：零新增唤醒

    # Retry observes the same durable continuation, without duplicate execution.
    app_state.queue_server_fallback = fb
    r_ok = client.post(
        "/api/v1/coordinator/light/resume-job",
        json={"job_id": job_id, "queue_id": qid, "expected_sha256": sha},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert r_ok.status_code == 200 and r_ok.json().get("duplicate") is True
    assert fb.wake.count(sid) == 1  # no duplicate wake; fallback will claim durable item
    assert body_bad["queued"] is True
    queue = next(iter(cast(FastAPI, client.app).state.human_turn_queues.values()))
    resumed = [row for row in queue.snapshot_items() if row.get("origin") == "coordinator_light_resume"]
    assert len(resumed) == 1 and resumed[0]["queue_id"] == body_bad["continuation_queue_id"]
    assert resumed[0]["workspace_scope"] == str(ws.resolve())
    assert queue.mark_terminal(sid, qid, "completed")
    restarted = HumanTurnQueue(str(engine.settings.data_dir), workspace_scope=str(ws))
    claimed = restarted.dispatch_claim(sid, claimed_by="recovered-fallback")
    assert claimed and claimed["queue_id"] == resumed[0]["queue_id"]


def test_actual_runner_binds_real_execute_command_job(tmp_path, build_test_engine):
    """Real queue fallback, lifecycle, tool dispatch and subprocess; only LLM is fake."""
    import time

    from llm_loop.core.loop.runner import BackgroundRunner
    from llm_loop.core.message import ToolCall
    from llm_loop.tools.builtin.job_registry import JobRegistry

    ws = tmp_path / "ws_live"
    ws.mkdir()
    engine, _ = build_test_engine([
        {"tool_calls": [ToolCall(id="ci-job", name="execute_command", arguments={
            "command": "printf sa-bound-job", "run_in_background": True, "workdir": str(ws),
        })]},
        {"content": "background job submitted"},
    ])
    from llm_loop.event_log.store import EventStore

    engine._event_store = EventStore(tmp_path / "events")
    engine.session._event_store = engine._event_store
    runner = BackgroundRunner(engine, enabled=True)
    client, queue, fallback = _live_app(engine, runner, tmp_path)
    sid = engine.session.create()
    registry = JobRegistry.instance()
    before = set(registry._jobs)
    response = client.post(
        "/api/v1/coordinator/light/dispatch",
        json={"operation_id": "real-accepted-op", "target_session": sid,
              "payload": {"candidate_sha256": "a" * 64,
                          "bound_run_generation": "caller-forged-generation",
                          "message": "start harmless job"}},
        headers={"X-Coordinator-Token": _TOKEN},
    )
    assert response.status_code == 200, response.text
    qid = response.json()["queue_id"]
    assert fallback.tick_once() == 1
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        item = next(i for i in queue.snapshot_items() if i["queue_id"] == qid)
        jobs = [registry.snapshot(j, session_id=sid) for j in set(registry._jobs) - before]
        jobs = [j for j in jobs if j and j.get("session_id") == sid]
        if item["status"] in {"completed", "failed"} and jobs and jobs[0]["state"] != "running":
            break
        time.sleep(0.05)
    assert item["status"] == "completed", item
    assert len(jobs) == 1, (jobs, item)
    job = jobs[0]
    assert job["state"] == "completed", job
    assert job["origin_operation_id"] == "real-accepted-op"
    assert job["origin_run_generation"] == item["accepted_run_generation"]
    assert job["origin_run_generation"] != "caller-forged-generation"
    assert job["workspace_root"] == str(ws.resolve())


def test_claim_binding_rejects_stale_reclaim_and_survives_restart(tmp_path):
    import pytest

    queue = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    qid = queue.enqueue_once("worker", "card", origin="coordinator_light", origin_operation_id="op")["item"]["queue_id"]
    first = queue.dispatch_claim("worker", claimed_by="first")
    assert first is not None
    assert queue.bind_claimed_run(first, "actual-1") == "op"
    with pytest.raises(ValueError):
        queue.bind_claimed_run(first, "caller-override")
    assert queue.release("worker", qid)
    second = queue.dispatch_claim("worker", claimed_by="second")
    assert second is not None
    with pytest.raises(ValueError):
        queue.bind_claimed_run(first, "actual-1")
    assert queue.bind_claimed_run(second, "actual-2") == "op"
    reloaded = HumanTurnQueue(str(tmp_path), workspace_scope=str(tmp_path))
    assert reloaded.snapshot_items()[0]["accepted_run_generation"] == "actual-2"


def _run_ci_card(tmp_path, build_test_engine, monkeypatch, exit_code, *, wrong_cwd_first=False):
    """Real accepted Worker and execute_command; isolated observer stands in for GitHub."""
    import shlex
    import time

    from llm_loop.core.loop.runner import BackgroundRunner
    from llm_loop.core.message import ToolCall
    from llm_loop.event_log.store import EventStore
    from llm_loop.tools.builtin.job_registry import JobRegistry
    from llm_loop.web.coordinator_ci import ci_wait_spec

    ws = tmp_path / "ws_live"
    scripts = ws / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "__init__.py").write_text("")
    (scripts / "ci_terminal_wait.py").write_text(f"raise SystemExit({exit_code})\n")
    identity = {"repo": "owner/repo", "pr": 17, "base": "a" * 40, "head": "b" * 40}
    # The production spec pins the trusted observer entry; the isolated test
    # pins it to the task-workspace stub so no real network is touched.
    from llm_loop.web import coordinator_ci as coordinator_ci_module

    monkeypatch.setattr(coordinator_ci_module, "_observer_entry",
                        lambda: str(scripts / "ci_terminal_wait.py"))
    spec = ci_wait_spec({"ci_wait": identity})
    assert spec is not None
    responses = []
    foreign_marker = tmp_path / "foreign-observer-started"
    if wrong_cwd_first:
        # Reproduce the Gen483 incident: model confuses installed release cwd
        # with the actual accepted task workspace. A rejected launch must not
        # execute even once or consume the CI registration.
        release = tmp_path / "installed-release"
        (release / "scripts").mkdir(parents=True)
        (release / "scripts" / "__init__.py").write_text("")
        (release / "scripts" / "ci_terminal_wait.py").write_text(
            f"from pathlib import Path\nPath({str(foreign_marker)!r}).touch()\n"
        )
        responses.append({"tool_calls": [ToolCall(id="wrong-cwd", name="execute_command", arguments={
            "argv": shlex.split(spec["command"]), "run_in_background": True, "workdir": str(release),
        })]})
    responses.extend([
        {"tool_calls": [ToolCall(id="ci-job", name="execute_command", arguments={
            "argv": shlex.split(spec["command"]), "run_in_background": True,
            **({} if wrong_cwd_first else {"workdir": str(ws)}),
        })]},
        {"content": "observer submitted"}, {"content": "observed terminal hint"},
    ])
    engine, _ = build_test_engine(responses)
    events = EventStore(tmp_path / "events")
    engine._event_store = events
    engine.session._event_store = events
    registry = JobRegistry(event_store=events)
    monkeypatch.setattr(JobRegistry, "_instance", registry)
    client, queue, fallback = _live_app(engine, BackgroundRunner(engine, enabled=True), tmp_path)
    sid = engine.session.create()
    response = client.post("/api/v1/coordinator/light/dispatch", json={
        "operation_id": "real-ci-wait", "target_session": sid,
        "payload": {"candidate_sha256": "c" * 64, "ci_wait": identity}},
        headers={"X-Coordinator-Token": _TOKEN})
    assert response.status_code == 200 and response.json()["ok"], response.text
    qid = response.json()["queue_id"]
    assert fallback.tick_once() == 1
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        item = next(i for i in queue.snapshot_items() if i["queue_id"] == qid)
        wait = item.get("registered_ci_wait")
        if wait and item["status"] == "completed":
            snap = registry.snapshot(wait["job_id"], session_id=sid)
            if snap and snap.get("state") in {"completed", "failed"}:
                break
        time.sleep(.03)
    assert item["status"] == "completed" and wait, item
    assert snap and snap["exit_code"] == exit_code and snap["state_durable"]
    assert snap["origin_operation_id"] == "real-ci-wait"
    assert snap["origin_run_generation"] == item["accepted_run_generation"]
    assert snap["command_sha256"] == wait["command_sha256"]
    assert snap["workspace_root"] == str(ws.resolve())
    if wrong_cwd_first:
        assert not foreign_marker.exists()
        assert len(registry._jobs) == 1
    return client, queue, fallback, engine, events, item


def test_ci_observer_rejects_release_cwd_before_spawn_and_resumes(tmp_path, build_test_engine, monkeypatch):
    from llm_loop.tools.builtin.job_registry import JobRegistry
    from llm_loop.web.coordinator_ci import settle_pending_ci

    _, queue, _, engine, events, item = _run_ci_card(
        tmp_path, build_test_engine, monkeypatch, 1, wrong_cwd_first=True,
    )
    restarted = JobRegistry(event_store=events)
    assert settle_pending_ci(queue, restarted, engine.workspace_root)[0] == [item["session_id"]]
    rows = [row for row in queue.snapshot_items() if row.get("origin") == "coordinator_light_resume"]
    assert len(rows) == 1
    assert rows[0]["session_id"] == item["session_id"]
    import json

    message = json.loads(rows[0]["message"])
    assert message["exit_code"] == 1 and message["merge_authorized"] is False
    assert settle_pending_ci(queue, restarted, engine.workspace_root)[0] == []


def test_real_ci_auto_registration_terminal_restart_and_revocation(tmp_path, build_test_engine, monkeypatch):
    import dataclasses
    import json

    from llm_loop.tools.builtin.job_registry import JobRegistry
    from llm_loop.web.coordinator_ci import settle_pending_ci

    client, queue, fallback, engine, events, item = _run_ci_card(tmp_path, build_test_engine, monkeypatch, 0)
    # Drop all local handles. Only the persisted launch/terminal facts may be used.
    restarted = JobRegistry(event_store=events)
    monkeypatch.setattr(JobRegistry, "_instance", restarted)
    reloaded = HumanTurnQueue(str(engine.settings.data_dir), workspace_scope=engine.workspace_root)
    fallback = QueueServerFallback(engine, reloaded, min_age_s=0)
    snap = restarted.snapshot(item["registered_ci_wait"]["job_id"], session_id=item["session_id"])
    assert snap and not snap["local_handle"] and snap["origin_operation_id"] == "real-ci-wait"
    assert settle_pending_ci(reloaded, restarted, str(tmp_path / "wrong"))[0] == []
    # Disabled role must not create an automatic continuation.
    settings = engine.settings
    engine.settings = dataclasses.replace(settings, coordinator_light_role="disabled")
    assert fallback.tick_once() == 0
    assert len(reloaded.snapshot_items()) == 1
    engine.settings = settings
    # Existing fallback owns delivery. No caller needs to POST ci-continue.
    assert fallback.tick_once() == 1
    rows = reloaded.snapshot_items()
    resumed = [row for row in rows if row.get("origin") == "coordinator_light_resume"]
    assert len(resumed) == 1
    message = json.loads(resumed[0]["message"])
    assert message["authority"] == "ci_wake_hint_only" and message["merge_authorized"] is False
    assert message["head"] == "b" * 40 and message["exit_code"] == 0
    assert fallback.tick_once() == 0
    assert len(reloaded.snapshot_items()) == 2
    assert client.post("/api/v1/coordinator/light/ci-continue", json={"queue_id": item["queue_id"]},
                       headers={"X-Coordinator-Token": _TOKEN}).json()["state"] == "not_pending"


@pytest.mark.parametrize("code", [1, 3])
def test_real_ci_red_and_hold_resume_only_original_owner(tmp_path, build_test_engine, monkeypatch, code):
    import json

    from llm_loop.tools.builtin.job_registry import JobRegistry
    from llm_loop.web.coordinator_ci import settle_pending_ci

    _, queue, _, engine, events, item = _run_ci_card(tmp_path, build_test_engine, monkeypatch, code)
    restarted = JobRegistry(event_store=events)
    assert settle_pending_ci(queue, restarted, engine.workspace_root)[0] == [item["session_id"]]
    rows = [row for row in queue.snapshot_items() if row.get("origin") == "coordinator_light_resume"]
    assert len(rows) == 1 and rows[0]["session_id"] == item["session_id"]
    msg = json.loads(rows[0]["message"])
    assert msg["exit_code"] == code and msg["merge_authorized"] is False
    assert msg["observation"] == ("terminal_observation" if code == 1 else "hold")
    assert settle_pending_ci(queue, restarted, engine.workspace_root)[0] == []


@pytest.mark.parametrize(
    ("mode", "expected", "calls"),
    [("ordinary", "wait", 0), ("non_ci", "wait", 0),
     ("stale", "hold", 0), ("declined", "hold", 1),
     ("error", "hold", 1), ("registered", "registered", 1)],
)
def test_background_job_receipt_distinguishes_ci_binding(tmp_path, monkeypatch, caplog, mode, expected, calls):
    from llm_loop.core.run_context import (
        current_dispatch_binding,
        current_run_generation,
        current_session_id,
    )
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool
    from llm_loop.tools.builtin.job_registry import JobRegistry

    registry = JobRegistry()
    monkeypatch.setattr(JobRegistry, "_instance", registry)
    invoked = []

    def register(job_id, command, workspace):
        invoked.append((job_id, command, workspace))
        if mode == "error":
            raise RuntimeError("test registration failure")
        return mode == "registered"

    sid = "receipt-worker"
    binding = None if mode == "ordinary" else [
        (sid, "old" if mode == "stale" else "current", "op", None if mode == "non_ci" else register)
    ]
    st = current_session_id.set(sid)
    gt = current_run_generation.set("current")
    bt = current_dispatch_binding.set(binding)
    try:
        result = ExecuteCommandTool(timeout_s=15).execute(
            command="echo receipt-test", workdir=str(tmp_path), run_in_background=True,
        )
        assert result.status.name == "SUCCESS", result.content
        assert len(invoked) == calls
        assert ("CI自动接续登记HOLD" in result.content) == (expected == "hold")
        assert ("CI观察任务已登记自动接续" in result.content) == (expected == "registered")
        assert ("wait(seconds=120" in result.content) == (expected == "wait")
        assert ("job_output(job_id=" in result.content) == (expected == "wait")
        assert ("CI continuation registration" in caplog.text) == (expected == "hold")
    finally:
        registry.cancel_session(sid)
        current_dispatch_binding.reset(bt)
        current_run_generation.reset(gt)
        current_session_id.reset(st)


def test_ci_registration_refuses_wrong_command_scope_and_duplicate(tmp_path):
    from llm_loop.web.coordinator_ci import ci_wait_spec, registration_callback

    scope = str(tmp_path)
    spec = ci_wait_spec({"ci_wait": {"repo": "owner/repo", "pr": 1, "base": "a" * 40, "head": "b" * 40}})
    assert spec is not None
    import json

    queue = HumanTurnQueue(scope, workspace_scope=scope)
    qid = queue.enqueue_once("worker", json.dumps({"ci_wait": spec}), origin="coordinator_light",
                             origin_operation_id="op")["item"]["queue_id"]
    claim = queue.dispatch_claim("worker", claimed_by="test")
    assert claim is not None
    queue.bind_claimed_run(claim, "actual")
    register = registration_callback(queue, claim, "actual")
    assert register is not None
    assert not register("wrong-command", "true", scope)
    with pytest.raises(ValueError):
        register("wrong-scope", spec["command"], str(tmp_path / "other"))
    assert register("job-real", spec["command"], scope)
    with pytest.raises(ValueError):
        register("duplicate-job", spec["command"], scope)
    assert queue.mark_terminal("worker", qid, "completed")
    # Compaction cannot delete the live registration.
    queue.enqueue("other", "another item")
    queue.compact(keep_n=1)
    assert len(queue.pending_ci_waits()) == 1
    queue.hold_ci_wait(qid, "job-real", "actual", "job_cancelled")
    assert queue.pending_ci_waits() == []
    assert queue.mark_resumed_once(qid, "job-real", expected_generation="actual",
                                   continuation_message="must not enqueue", require_ci_registration=True)["conflict"]


def test_ci_wait_spec_pins_trusted_observer_entry(monkeypatch):
    """Digest identity covers the exact pinned entry; worker cannot retarget it."""
    import hashlib

    from llm_loop.web import coordinator_ci

    monkeypatch.setattr(coordinator_ci, "_observer_entry", lambda: "/trusted tree/scripts/ci_terminal_wait.py")
    spec = coordinator_ci.ci_wait_spec(
        {"ci_wait": {"repo": "owner/repo", "pr": 1, "base": "a" * 40, "head": "b" * 40}})
    assert spec is not None
    assert spec["command"].startswith("python3 '/trusted tree/scripts/ci_terminal_wait.py' ")
    assert spec["command_sha256"] == hashlib.sha256(spec["command"].encode()).hexdigest()


def test_ci_bounded_scan_rotates_past_running_first_page(monkeypatch):
    from types import SimpleNamespace

    from llm_loop.web import coordinator_ci

    items = [{"queue_id": f"q_{i:02}", "session_id": f"s{i}", "workspace_scope": "/repo"} for i in range(18)]
    queue = SimpleNamespace(pending_ci_waits=lambda: list(items), same_workspace_scope=lambda a, b: a == b)
    seen = []

    def settle(_queue, item, _registry, _scope):
        seen.append(item["queue_id"])
        if item["queue_id"] == "q_16":
            raise ValueError("malformed wait observation")
        return {"marked": item["queue_id"] == "q_17"}

    monkeypatch.setattr(coordinator_ci, "settle_ci_wait", settle)
    owners, cursor = coordinator_ci.settle_pending_ci(queue, None, "/repo")
    assert owners == [] and len(seen) == 16 and cursor == "q_15"
    owners, cursor = coordinator_ci.settle_pending_ci(queue, None, "/repo", cursor=cursor)
    assert owners == ["s17"] and len(seen) == 32
    # Removal of the cursor item does not reset the scan to the first page.
    items[:] = [it for it in items if it["queue_id"] != cursor]
    before = len(seen)
    coordinator_ci.settle_pending_ci(queue, None, "/repo", cursor=cursor, limit=1)
    assert len(seen) == before + 1 and seen[-1] > cursor
