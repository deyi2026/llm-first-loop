"""S4（简化包 2026-09-22 下午二）：LFL 自主重启闭环的三个机械不变量。

* S4a 物理重启 rc/输出不受调用方 stdio 生死影响：inline CLI（S3）把
  restart_mirror 的 stdout 继承给调用方管道——2026-09-22 15:12 gen66 事故
  （svc-8011bb79，rc=-13 SIGPIPE，回执未写、web 停后未起、屏障死窗）证明
  管道读端先死会把脚本杀死在第一次写输出上。不变量：脚本输出必须落
  per-action durable 日志，rc 必须是脚本自身退出状态。
* S4b 终态 owner 的屏障可被后续 restart 接管：§8.3 docstring 承诺
  "until an operator or a follow-up operation handles them"，但
  accept_restart 对屏障冲突一律拒绝，模型无自恢复路径。不变量：owner
  动作已终态（failed/succeeded）→ 新动作接管（留审计）；owner 非终态或
  未知 → 仍 fail-closed 拒绝。
* S4c 模型侧 publish：ServiceControlTool 增加 publish 动作，复用 CLI 的
  全部机械边界（干净 git 树 + webui 产物 hash + generation CAS），模型可
  自主完成 build→publish→restart→verify 闭环。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC
from pathlib import Path

import pytest

import llm_loop.runtime.service_control as sc
from llm_loop.runtime.service_control import (
    ManagedServiceDeploymentStore,
    run_action_worker,
)
from llm_loop.tools.builtin.service_control import ServiceControlTool


def _git_fixture(tmp_path: Path, *, script_body: str | None = None) -> None:
    """Clean git repo with webui/dist and a restart_mirror.sh fixture."""
    dist = tmp_path / "webui" / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html>fixture</html>\n", encoding="utf-8")
    scripts = tmp_path / "scripts"
    scripts.mkdir(exist_ok=True)
    script = scripts / "restart_mirror.sh"
    script.write_text(script_body or "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@test.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )


def _publish_gen1(tmp_path: Path) -> sc.ManagedServiceDeployment:
    deployment = sc.build_deployment(
        code_root=str(tmp_path), runtime_root=str(tmp_path), generation=1
    )
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    store.compare_and_swap(deployment, expected_generation=0)
    return deployment


# ---------------------------------------------------------------------------
# S4a: durable stdio for the physical restart subprocess
# ---------------------------------------------------------------------------

_CHILD_RUN_WORKER = """
import sys
from pathlib import Path
from llm_loop.runtime.service_control import (
    ManagedServiceDeploymentStore,
    run_action_worker,
)
store = ManagedServiceDeploymentStore(sys.argv[1])
raise SystemExit(run_action_worker(store, sys.argv[2]) or 0)
"""


def test_physical_restart_survives_dead_caller_stdout_pipe(tmp_path: Path) -> None:
    """Incident repro: caller's stdout pipe dies before the script writes.

    The physical restart must complete (or fail) on its own terms: output
    lands in the per-action durable log and the recorded rc is the script's
    own exit status, never a pipe-signal artifact like -13.
    """
    _git_fixture(
        tmp_path,
        script_body="#!/usr/bin/env bash\nset -euo pipefail\necho attempt-output\nexit 3\n",
    )
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    # Child process reproduces the inline CLI under a dead stdout pipe: the
    # parent closes the read end immediately, so any inherited write SIGPIPEs.
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CHILD_RUN_WORKER,
            str(tmp_path / "data"),
            action.action_id,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(sc.__file__).resolve().parents[2]),
        },
        cwd=str(tmp_path),
    )
    proc.stdout.close()  # type: ignore[union-attr]
    proc.stderr.close()  # type: ignore[union-attr]
    proc.wait(timeout=30)

    final = store.read_action(action.action_id)
    assert final is not None
    # EVO-202614-e838325d：脚本自身 exit 3 = starting 超窗语义（进程存活、
    # warmup+WS 未完成）——非物理失败、非管道伪影；屏障 keep、不全局回滚。
    assert final.status == "starting", final.detail
    # The script exited 3; the recorded rc must be 3, not -13 (SIGPIPE).
    assert "rc=-13" not in final.detail, final.detail
    assert "rc=3" in final.detail, final.detail
    # Full output is durably recoverable per attempt, independent of caller stdio.
    log_path = tmp_path / "data" / "service-control-restart-logs" / f"{action.action_id}.log"
    assert log_path.is_file(), "per-action restart log missing"
    assert "attempt-output" in log_path.read_text(encoding="utf-8")


def test_restart_log_path_cited_in_failure_detail(tmp_path: Path) -> None:
    """Failure detail must point operators/models at the durable log."""
    _git_fixture(
        tmp_path,
        script_body="#!/usr/bin/env bash\nset -euo pipefail\necho boom\nexit 4\n",
    )
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    rc = run_action_worker(store, action.action_id)
    assert rc != 0
    final = store.read_action(action.action_id)
    assert final is not None
    assert f"{action.action_id}.log" in (final.detail or "")


# ---------------------------------------------------------------------------
# S4b: barrier takeover by a follow-up restart action
# ---------------------------------------------------------------------------

def _fail_action_keep_barriers(
    store: ManagedServiceDeploymentStore, action_id: str
) -> None:
    """Reproduce the incident shape: running -> failed keeps barriers (§8.3)."""
    store.update_action(action_id, status="running", detail="")
    store.update_action(action_id, status="failed", detail="restart_mirror rc=-13")


def test_new_restart_adopts_barriers_of_terminal_failed_owner(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    first = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    _fail_action_keep_barriers(store, first.action_id)
    assert store.barriers.blocked("web") is not None  # kept fail-closed

    # Follow-up operation handles them (§8.3 docstring promise, made mechanical).
    second = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )

    for service in ("web", "feishu", "learning"):
        barrier = store.barriers.blocked(service)
        assert barrier is not None
        assert barrier.operation_id == second.action_id
    # Append-only adoption audit trail (previous owner must stay attributable).
    audit = tmp_path / "data" / "audit" / "service_barrier_adoptions.jsonl"
    assert audit.is_file()
    lines = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x]
    # 4 条 = web/feishu/wecom/learning 四个受管服务的屏障接管（wecom 纳管后随 all 目标接管）
    assert len(lines) == 4
    assert {line["previous_owner"] for line in lines} == {first.action_id}
    assert {line["operation_id"] for line in lines} == {second.action_id}


def test_new_restart_still_conflicts_with_non_terminal_owner(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )  # stays "accepted" (non-terminal): a live operation owns the barriers

    # Existing contract: barrier conflicts surface as DeploymentGenerationConflictError.
    with pytest.raises(sc.DeploymentGenerationConflictError):
        store.accept_restart(
            target="all",
            expected_generation=deployment.generation,
            requester_session_id="",
        )
    # Rejection leaves a durable failed acceptance record (auditability).
    actions = sorted(store.actions_dir.glob("*.json"))
    assert actions
    rejected = [
        sc.ServiceControlAction.from_dict(json.loads(p.read_text(encoding="utf-8")))
        for p in actions
    ]
    assert any(a.status == "failed" for a in rejected)


def test_new_restart_still_conflicts_with_unknown_owner(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    # Foreign/corrupt ownership stays operator-only (fail-closed).
    store.barriers.establish("web", operation_id="svc-nonexistent0000", reason="restart")
    with pytest.raises(sc.DeploymentGenerationConflictError):
        store.accept_restart(
            target="web",
            expected_generation=deployment.generation,
            requester_session_id="",
        )


# ---------------------------------------------------------------------------
# S4c: model-facing publish action
# ---------------------------------------------------------------------------

def _tool(store: ManagedServiceDeploymentStore) -> ServiceControlTool:
    return ServiceControlTool(
        store=store, worker_spawner=lambda action_id: None, session_id_getter=lambda: "sess"
    )


def test_tool_publish_advances_desired_generation(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)

    result = tool.execute(action="publish", code_root=str(tmp_path), expected_generation=0)
    assert result.status == "success", result.content
    body = json.loads(result.content)
    deployment = store.read()
    assert deployment is not None
    assert deployment.generation == 1
    # EVO-20261007-9c6eccf3: code_root 绑定物化的 release checkout（固定 HEAD）。
    assert deployment.code_root == str((tmp_path / ".releases" / deployment.git_head).resolve())
    assert body["published"]["generation"] == 1
    # EVO-20260924-dc3c7c78：成功回执必须同眼暴露收敛快照——gen1 发布后
    # 三服务尚无覆盖该代的 succeeded 回执，lagging 应列出全部。
    convergence = body["convergence"]
    assert convergence["desired_generation"] == 1
    assert sorted(convergence["lagging"]) == ["feishu", "learning", "web", "wecom"]
    assert convergence["services"]["web"]["stable_generation"] is None
    assert convergence["read_only"] is True
    head = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert deployment.git_head == head


def test_tool_publish_receipt_lists_restart_required(tmp_path: Path) -> None:
    """[回执只说"对 lagging 逐个 restart"] → [FAIL]：直接把清单给出来。

    ``restart_required`` 与 ``convergence.lagging`` 同源（判据都是
    stable_generation != desired_generation），不另立第二套判定；调用方不必
    自己拿 status 逐服务比 matches_desired_generation。
    """
    _git_fixture(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)

    result = tool.execute(action="publish", code_root=str(tmp_path), expected_generation=0)
    assert result.status == "success", result.content
    body = json.loads(result.content)

    assert set(body["restart_required"]) == set(body["convergence"]["lagging"])
    assert sorted(body["restart_required"]) == ["feishu", "learning", "web", "wecom"]
    assert "restart_required" in body["next"]


def test_tool_publish_rejects_stale_expected_generation(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)
    assert tool.execute(action="publish", code_root=str(tmp_path), expected_generation=0).status == "success"

    result = tool.execute(action="publish", code_root=str(tmp_path), expected_generation=0)
    assert result.status == "failure", result.content
    assert "expected=0 current=1" in result.content


def test_tool_publish_rejects_dirty_worktree(tmp_path: Path) -> None:
    _git_fixture(tmp_path)
    (tmp_path / "webui" / "dist" / "index.html").write_text(
        "<html>drifted</html>\n", encoding="utf-8"
    )
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)

    result = tool.execute(action="publish", code_root=str(tmp_path), expected_generation=0)
    assert result.status == "failure", result.content
    assert "clean" in result.content
    assert store.read() is None

def test_tool_publish_omits_expected_generation_defaults_to_current(tmp_path: Path) -> None:
    """expected_generation 可省略：缺省自动取当前 desired 代做 CAS，无需先 status。

    模型只需说『publish 这个 code_root』；工具内部读当前代（无记录则 0）。
    """
    _git_fixture(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)

    result = tool.execute(action="publish", code_root=str(tmp_path))
    assert result.status == "success", result.content
    deployment = store.read()
    assert deployment is not None
    assert deployment.generation == 1

    # 二次 publish（省略 expected_generation）→ 自动以 1 为 expected 推进到 2
    result = tool.execute(action="publish", code_root=str(tmp_path))
    assert result.status == "success", result.content
    deployment = store.read()
    assert deployment is not None
    assert deployment.generation == 2
    # 显式传入（新参数仍是 CAS 基线，语义不变）
    assert tool.execute(
        action="publish", code_root=str(tmp_path), expected_generation=2
    ).status == "success"
    assert store.read() is not None and store.read().generation == 3


def test_tool_restart_omits_expected_generation_defaults_to_current(tmp_path: Path) -> None:
    """restart 的 expected_generation 可省略：缺省取当前 desired 代，成功受理。"""
    _git_fixture(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    tool = _tool(store)
    store.compare_and_swap(
        sc.build_deployment(
            code_root=str(tmp_path), runtime_root=str(tmp_path), generation=1
        ),
        expected_generation=0,
    )

    result = tool.execute(action="restart", target="web")
    assert result.status == "success", result.content
    assert "svc-" in (result.content or "")

    # 显式传错代仍然拒绝（CAS 语义不因缺省而失效）
    tool2 = _tool(store)
    bad = tool2.execute(action="restart", target="web", expected_generation=99)
    assert bad.status == "failure", bad.content
    assert "generation" in bad.content


# ---------------------------------------------------------------------------
# Owner 2026-12-16 00:45 步骤2/3：starting per-service coverage 消费 +
# 失效屏障自动解除（reap_orphaned_service_barriers）
# ---------------------------------------------------------------------------

_RECEIPT_RC3_FIXTURE_BODY = r'''#!/usr/bin/env bash
set -euo pipefail
mkdir -p data
printf '%s\n' "{\"ts\": \"$(date +%Y-%m-%dT%H:%M:%S%z)\", \"action\": \"all\", \"rc\": 3, \"git_head\": \"head\", \"git_head_full\": \"head\", \"detail\": \"web_stopped=1 feishu_stopped=1 learning_stopped=1 wecom_stopped=1 web_rc=0 feishu_rc=3 learning_rc=0 wecom_rc=0\", \"action_id\": \"${LFL_RESTART_ACTION_ID:-}\", \"stage_fact\": \"starting_timeout\", \"authority\": \"service_control\", \"authoritative\": true}" > data/restart-receipt.json
echo starting-over-window
exit 3
'''


def _make_failed_keep_store(tmp_path: Path):
    """Incident shape：running → failed（§8.3 推断 keep），四服务屏障全 keep.

    tmp_path 必须是本用例专属目录（内部建 git repo + store；多分支复用同一
    tmp_path 会因 store generation 已推进而 gen 冲突）。
    """
    _git_fixture(tmp_path)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    store.update_action(action.action_id, status="running", detail="")
    store.update_action(action.action_id, status="failed", detail="restart_mirror rc=1 keep")
    return store, deployment, action


def _write_converged_evidence(tmp_path: Path, deployment) -> None:
    """四服务「身份匹配 desired + pid 活 + audit ok」与「桥空闲」的物理证据."""
    live_pid = os.getpid()
    runtime_dir = tmp_path / "data" / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for service in ("web", "feishu", "learning", "wecom"):
        (runtime_dir / f"runtime_manifest.{service}.json").write_text(
            json.dumps(
                {
                    "service": service,
                    "pid": live_pid,
                    "git_head": deployment.git_head,
                    "started_at": sc._local_now(),
                    "audit_write_health": {"ok": True},
                }
            ),
            encoding="utf-8",
        )
    # 桥心跳空闲判据（_target_idle_state）：processing_msg_id 空 + queue_depth 0
    for bridge in ("feishu", "wecom"):
        (tmp_path / "data" / f"{bridge}_heartbeat.json").write_text(
            json.dumps({"processing_msg_id": "", "queue_depth": 0}),
            encoding="utf-8",
        )


def test_starting_rc3_releases_ready_services_per_receipt(tmp_path: Path) -> None:
    """all 目标 rc=3：回执 coverage 可信 → rc==0 服务释放屏障，starting 服务
    keep；action 置 starting 且 detail 记录 per-service coverage."""
    _git_fixture(tmp_path, script_body=_RECEIPT_RC3_FIXTURE_BODY)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    rc = run_action_worker(store, action.action_id)
    assert rc == 3
    final = store.read_action(action.action_id)
    assert final is not None
    assert final.status == "starting", final.detail
    assert "per-service coverage" in (final.detail or "")
    # coverage: web/learning/wecom rc=0 → 释放；feishu rc=3 → keep
    assert store.barriers.blocked("web") is None
    assert store.barriers.blocked("learning") is None
    assert store.barriers.blocked("wecom") is None
    kept = store.barriers.blocked("feishu")
    assert kept is not None
    assert kept.operation_id == action.action_id
    audit_text = " ".join(
        p.read_text(encoding="utf-8")
        for p in (tmp_path / "data" / "audit").glob("*.jsonl")
    )
    assert "release_service_ready_during_starting" in audit_text


def test_starting_rc3_untrusted_receipt_keeps_all(tmp_path: Path) -> None:
    """rc=3 但回执身份不可信（action_id 不符=上一次动作残留）→ keep 全体，
    绝不按不可信凭据释放任何屏障。"""
    stale_body = r'''#!/usr/bin/env bash
set -euo pipefail
mkdir -p data
printf '%s\n' "{\"ts\": \"$(date +%Y-%m-%dT%H:%M:%S%z)\", \"action\": \"all\", \"rc\": 3, \"detail\": \"web_rc=0 feishu_rc=3 learning_rc=0 wecom_rc=0\", \"action_id\": \"svc-stale-previous-run\", \"stage_fact\": \"starting_timeout\"}" > data/restart-receipt.json
exit 3
'''
    _git_fixture(tmp_path, script_body=stale_body)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    rc = run_action_worker(store, action.action_id)
    assert rc == 3
    final = store.read_action(action.action_id)
    assert final is not None and final.status == "starting"
    for service in ("web", "feishu", "learning", "wecom"):
        barrier = store.barriers.blocked(service)
        assert barrier is not None, service
        assert barrier.operation_id == action.action_id


def test_consume_starting_receipt_identity_gate(tmp_path: Path) -> None:
    """_consume_starting_receipt_per_service 身份闸：scope/rc/action_id 不符
    一律空 dict（不可信）；非受管服务名过滤掉。"""
    receipt = tmp_path / "data" / "restart-receipt.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    created = sc._local_now()
    payload = {
        "ts": created,
        "action": "all",
        "rc": 3,
        "detail": "web_rc=0 feishu_rc=3 bogus_rc=9 wecom_rc=0",
        "action_id": "svc-abc",
        "stage_fact": "starting_timeout",
    }
    receipt.write_text(json.dumps(payload), encoding="utf-8")

    cov = sc._consume_starting_receipt_per_service(
        tmp_path, target="all", rc=3, action_id="svc-abc", action_created_at=created
    )
    assert cov == {"web": 0, "feishu": 3, "wecom": 0}
    # scope 不符
    assert sc._consume_starting_receipt_per_service(
        tmp_path, target="web", rc=3, action_id="svc-abc", action_created_at=created
    ) == {}
    # rc 不符
    assert sc._consume_starting_receipt_per_service(
        tmp_path, target="all", rc=1, action_id="svc-abc", action_created_at=created
    ) == {}
    # action_id 不符
    assert sc._consume_starting_receipt_per_service(
        tmp_path, target="all", rc=3, action_id="svc-other", action_created_at=created
    ) == {}
    # 陈旧回执（ts 真早于 action 创建整秒）→ 不可信
    stale_payload = dict(payload)
    stale_payload["ts"] = "2020-01-01T00:00:00+00:00"
    receipt.write_text(json.dumps(stale_payload), encoding="utf-8")
    assert sc._consume_starting_receipt_per_service(
        tmp_path,
        target="all",
        rc=3,
        action_id="svc-abc",
        action_created_at=created,
    ) == {}
    # 同秒截断容忍（生产回执 timespec=seconds）：ts 与创建同秒 → 不算陈旧
    same_second = dict(payload)
    same_second["ts"] = created.split(".")[0] + created[-6:]  # 微秒→秒截断保时区
    receipt.write_text(json.dumps(same_second), encoding="utf-8")
    assert sc._consume_starting_receipt_per_service(
        tmp_path,
        target="all",
        rc=3,
        action_id="svc-abc",
        action_created_at=created,
    ) == {"web": 0, "feishu": 3, "wecom": 0}


def test_reap_orphaned_releases_failed_owner_when_converged(tmp_path: Path) -> None:
    """正例：failed+keep、desired 未前进、无在途动作、worker 无、身份健康、
    服务空闲 → 四服务屏障自动解除；action 保持 failed（不冒充成功）。"""
    store, deployment, action = _make_failed_keep_store(tmp_path)
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is not None  # keep 前提（§8.3）
    _write_converged_evidence(tmp_path, deployment)

    results = sc.reap_orphaned_service_barriers(store)
    released = {r["service"] for r in results if r["released"]}
    assert released == {"web", "feishu", "learning", "wecom"}
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is None
    # 核心不变量：真实失败不被改写
    final = store.read_action(action.action_id)
    assert final is not None
    assert final.status == "failed"
    # 不冒充成功：无 verify 记账（字段默认空串 = 未核验）
    assert final.verify_verdict == ""
    audit_text = " ".join(
        p.read_text(encoding="utf-8")
        for p in (tmp_path / "data" / "audit").glob("*.jsonl")
    )
    assert "auto_release_orphaned_barrier" in audit_text


def test_reap_orphaned_survives_corrupt_owner_record(tmp_path: Path) -> None:
    """独审 P1 反例：owner action 记录 corrupt（非法 JSON）→ reaper 不得
    外溢异常，四服务屏障 fail-closed keep（owner_record_missing_or_unreadable）。"""
    store, deployment, action = _make_failed_keep_store(tmp_path)
    corrupt = next(
        p for p in store.actions_dir.glob("*.json") if action.action_id in p.name
    )
    corrupt.write_text("{corrupt", encoding="utf-8")
    _write_converged_evidence(tmp_path, deployment)

    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)
    kept_reasons = {r["service"]: r["reason"] for r in results}
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is not None
        assert "owner_record_missing_or_unreadable" in kept_reasons[service]


def test_reap_orphaned_corrupt_owner_then_accept_recovers(tmp_path: Path) -> None:
    """独审 P1 后续链路：corrupt owner 残留下 reaper 保持 fail-closed、屏障
    互斥使后续 accept 正确被拒（冲突对外为 DeploymentGenerationConflictError，
    旧归属不受扰）；运维恢复合法 owner 记录后 reaper 正常解除、后续 accept
    正常接管（corrupt 不毒化 store/reaper）。"""
    store, deployment, action = _make_failed_keep_store(tmp_path)
    corrupt = next(
        p for p in store.actions_dir.glob("*.json") if action.action_id in p.name
    )
    raw = corrupt.read_text(encoding="utf-8")
    corrupt.write_text("{corrupt", encoding="utf-8")
    _write_converged_evidence(tmp_path, deployment)
    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)

    # corrupt 残留 + 旧屏障持有 → 后续 accept 正确被拒（屏障互斥、旧归属不受扰）
    # 既有契约（L210 先例）：barrier 冲突对外呈现为 DeploymentGenerationConflictError
    with pytest.raises(sc.DeploymentGenerationConflictError):
        store.accept_restart(
            target="web",
            expected_generation=deployment.generation,
            requester_session_id="",
        )
    kept = store.barriers.blocked("web")
    assert kept is not None and kept.operation_id == action.action_id

    # 运维修复：恢复合法 owner 记录内容（损坏修复而非删除——删除=
    # owner_record_missing，fail-closed keep 亦为正确行为）；真实 failed
    # 不被冒充成功
    corrupt.write_text(raw, encoding="utf-8")
    restored = store.read_action(action.action_id)
    assert restored is not None and restored.status == "failed"
    results3 = sc.reap_orphaned_service_barriers(store)
    released = {r["service"] for r in results3 if r["released"]}
    assert released == {"web", "feishu", "learning", "wecom"}
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is None

    # 屏障解除后后续 accept 正常接管（corrupt 不毒化后续链路）
    action2 = store.accept_restart(
        target="web",
        expected_generation=deployment.generation,
        requester_session_id="",
    )
    assert action2.action_id != action.action_id


def test_reap_orphaned_fail_closed_on_guard_failures(tmp_path: Path) -> None:
    """反例矩阵：任一核验环不满足 → fail-closed keep。

    1) 其他非终态 action 在飞；2) desired 已前进；3) owner 非 orphaned
    形态（accepted）；4) owner worker 活；5) 身份不符（git_head 漂移）。
    各分支用独立子目录（fixture 内建 git repo + store，共享会 gen 冲突）。
    """
    # 1) 其他非终态 action 在飞（ghost 记录，不触屏障——accept 会 adopt
    #    改变 owner，无法命中本环；waiting reaper 管 accepted/waiting 形态）
    case1 = tmp_path / "case1-inflight"
    case1.mkdir()
    store, deployment, action = _make_failed_keep_store(case1)
    _write_converged_evidence(case1, deployment)
    import dataclasses

    ghost = dataclasses.replace(
        action, action_id="svc-ghost-inflight", status="waiting_for_idle"
    )
    store._write_action_unlocked(ghost)
    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)
    assert any(r["reason"] == "other_actions_in_flight" for r in results)

    # 2) desired 已前进（gen2 发布后旧代 owner 不由本路径代答）
    case2 = tmp_path / "case2-advanced"
    case2.mkdir()
    store2, deployment2, action2 = _make_failed_keep_store(case2)
    _write_converged_evidence(case2, deployment2)
    gen2 = sc.build_deployment(
        code_root=str(case2), runtime_root=str(case2), generation=2
    )
    store2.compare_and_swap(gen2, expected_generation=1)
    results2 = sc.reap_orphaned_service_barriers(store2)
    assert all(not r["released"] for r in results2)
    assert any(r["reason"] == "desired_advanced_or_missing" for r in results2)

    # 3) owner 非 orphaned（accepted，归 waiting reaper 管）
    case3 = tmp_path / "case3-accepted"
    case3.mkdir()
    store3, deployment3, action3 = _make_failed_keep_store(case3)
    _write_converged_evidence(case3, deployment3)
    # fresh accept 已 adopt 终态 owner 的屏障（S4b）——屏障 owner=fresh(accepted)
    store3.accept_restart(
        target="all", expected_generation=deployment3.generation, requester_session_id=""
    )
    results3 = sc.reap_orphaned_service_barriers(store3)
    assert all(not r["released"] for r in results3)
    assert any(
        r["reason"].startswith("owner_not_orphaned status=accepted") for r in results3
    )

    # 4) owner worker 活（在途副作用，绝不解除）
    case4 = tmp_path / "case4-alive"
    case4.mkdir()
    store4, deployment4, action4 = _make_failed_keep_store(case4)
    _write_converged_evidence(case4, deployment4)
    alive = store4.read_action(action4.action_id)
    assert alive is not None
    store4._write_action_unlocked(
        dataclasses.replace(alive, worker_pid=os.getpid(), updated_at=sc._local_now())
    )
    results4 = sc.reap_orphaned_service_barriers(store4)
    assert all(not r["released"] for r in results4)
    assert any(r["reason"] == "owner_worker_alive" for r in results4)

    # 5) 身份不符（服务跑的是漂移 git_head）
    case5 = tmp_path / "case5-drift"
    case5.mkdir()
    store5, deployment5, action5 = _make_failed_keep_store(case5)
    runtime_dir = case5 / "data" / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for service in ("web", "feishu", "learning", "wecom"):
        (runtime_dir / f"runtime_manifest.{service}.json").write_text(
            json.dumps(
                {
                    "service": service,
                    "pid": os.getpid(),
                    "git_head": "drifted-head-not-desired",
                    "started_at": sc._local_now(),
                    "audit_write_health": {"ok": True},
                }
            ),
            encoding="utf-8",
        )
    for bridge in ("feishu", "wecom"):
        (case5 / "data" / f"{bridge}_heartbeat.json").write_text(
            json.dumps({"processing_msg_id": "", "queue_depth": 0}),
            encoding="utf-8",
        )
    results5 = sc.reap_orphaned_service_barriers(store5)
    assert all(not r["released"] for r in results5)
    assert any(r["reason"].startswith("identity_unverified") for r in results5)
    for service in ("web", "feishu", "learning", "wecom"):
        assert store5.barriers.blocked(service) is not None


# ---------------------------------------------------------------------------
# guard4「真正在途」语义（R9 subagent_1b125721f833 P1 修复）：历史 starting /
# stale-running 记录不再永久毒化 reaper；活 worker / 未知记录仍 fail-closed。
# ---------------------------------------------------------------------------


def _make_dead_pid() -> int:
    """确定性死 pid：起一个立即退出的子进程并 wait（pid 必已终止）。"""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=30)
    return proc.pid


def test_reap_survives_historical_starting_record(tmp_path: Path) -> None:
    """P1 正例：历史 starting 记录（rc=3 观察态、worker 已 return）存在时，
    failed+keep 孤儿屏障照常解除——auto-release 不再在首次 rc=3 后自锁。"""
    import dataclasses

    case = tmp_path / "p1-starting-history"
    case.mkdir()
    store, deployment, action = _make_failed_keep_store(case)
    _write_converged_evidence(case, deployment)
    store._write_action_unlocked(
        dataclasses.replace(
            action,
            action_id="svc-hist-starting-1",
            status="starting",
            worker_pid=_make_dead_pid(),
            updated_at=sc._local_now(),
        )
    )
    results = sc.reap_orphaned_service_barriers(store)
    released = {r["service"] for r in results if r["released"]}
    assert released == {"web", "feishu", "learning", "wecom"}
    assert not any(
        r["reason"] == "other_actions_in_flight" for r in results
    )


def test_reap_survives_consecutive_slow_start_rounds(tmp_path: Path) -> None:
    """P1 正例（连续两次慢启动）：两轮 all restart 各留一条 starting 记录，
    不同服务的孤儿屏障仍被清理——逐次累积不再使 reaper 永久失效。"""
    import dataclasses

    case = tmp_path / "p1-two-slow-rounds"
    case.mkdir()
    store, deployment, action = _make_failed_keep_store(case)
    _write_converged_evidence(case, deployment)
    for i in (1, 2):
        store._write_action_unlocked(
            dataclasses.replace(
                action,
                action_id=f"svc-hist-starting-{i}",
                status="starting",
                worker_pid=_make_dead_pid(),
                updated_at=sc._local_now(),
            )
        )
    results = sc.reap_orphaned_service_barriers(store)
    released = {r["service"] for r in results if r["released"]}
    assert released == {"web", "feishu", "learning", "wecom"}


def test_reap_blocked_by_alive_worker_of_starting_record(tmp_path: Path) -> None:
    """P1 反例（不忽略全部 starting）：starting 记录的 worker 仍活（异常形态）
    → 保守在途，孤儿屏障 keep。"""
    import dataclasses

    case = tmp_path / "p1-starting-alive-worker"
    case.mkdir()
    store, deployment, action = _make_failed_keep_store(case)
    _write_converged_evidence(case, deployment)
    store._write_action_unlocked(
        dataclasses.replace(
            action,
            action_id="svc-starting-alive-worker",
            status="starting",
            worker_pid=os.getpid(),
            updated_at=sc._local_now(),
        )
    )
    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)
    assert any(r["reason"] == "other_actions_in_flight" for r in results)


def test_reap_stale_running_respects_grace_window(tmp_path: Path) -> None:
    """P1 两面例：running 死 worker 在 grace 窗口内保守在途（keep）；超窗后
    归入 stale 形态（不再毒化）→ 孤儿屏障可解除。"""
    import dataclasses
    from datetime import datetime, timedelta

    case = tmp_path / "p1-stale-running-grace"
    case.mkdir()
    store, deployment, action = _make_failed_keep_store(case)
    _write_converged_evidence(case, deployment)
    dead_pid = _make_dead_pid()
    # grace 内：死 worker running + updated_at=now → 保守在途
    store._write_action_unlocked(
        dataclasses.replace(
            action,
            action_id="svc-recent-dead-running",
            status="running",
            worker_pid=dead_pid,
            updated_at=sc._local_now(),
        )
    )
    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)
    assert any(r["reason"] == "other_actions_in_flight" for r in results)
    # 超过 grace（_STALE_PID_GRACE_S=30 → 拨老 31s）：stale，不再阻止
    stale_ts = (
        (datetime.now(UTC) - timedelta(seconds=31))
        .astimezone()
        .isoformat()
    )
    store._write_action_unlocked(
        dataclasses.replace(
            action,
            action_id="svc-recent-dead-running",
            status="running",
            worker_pid=dead_pid,
            updated_at=stale_ts,
        )
    )
    results2 = sc.reap_orphaned_service_barriers(store)
    released = {r["service"] for r in results2 if r["released"]}
    assert released == {"web", "feishu", "learning", "wecom"}


def test_reap_blocked_by_unreadable_action_record(tmp_path: Path) -> None:
    """P1 反例（未知不放行）：存在不可读 action 记录 → 无法证明无在途副作用
    → fail-closed keep（unreadable_action_records）。"""
    case = tmp_path / "p1-unreadable"
    case.mkdir()
    store, deployment, action = _make_failed_keep_store(case)
    _write_converged_evidence(case, deployment)
    junk = store.actions_dir / "svc-corrupt-record.json"
    junk.write_text("{not-valid-json", encoding="utf-8")
    results = sc.reap_orphaned_service_barriers(store)
    assert all(not r["released"] for r in results)
    assert any(r["reason"] == "unreadable_action_records" for r in results)


# ---------------------------------------------------------------------------
# starting 状态延迟核验：身份/进程/健康全通过 → 自动登记 succeeded 回执
# ---------------------------------------------------------------------------


def _make_starting_action(tmp_path: Path):
    _git_fixture(tmp_path)
    deployment = _publish_gen1(tmp_path)
    store = ManagedServiceDeploymentStore(tmp_path / "data")
    action = store.accept_restart(
        target="all", expected_generation=deployment.generation, requester_session_id=""
    )
    store.update_action(
        action.action_id,
        status="starting",
        detail="restart_mirror rc=3 starting_timeout (process alive; warmup over window)",
    )
    return store, deployment, action


def _write_delayed_verify_evidence(
    tmp_path: Path,
    deployment,
    *,
    feishu_state: str = "connected",
    wecom_state: str = "authenticated",
) -> None:
    """四服务 manifest（身份/pid/健康）+ 桥心跳健康证据；无 .env 跳过 HTTP 探针."""
    live_pid = os.getpid()
    runtime_dir = tmp_path / "data" / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for service in ("web", "feishu", "learning", "wecom"):
        (runtime_dir / f"runtime_manifest.{service}.json").write_text(
            json.dumps(
                {
                    "service": service,
                    "pid": live_pid,
                    "git_head": deployment.git_head,
                    "started_at": sc._local_now(),
                    "audit_write_health": {"ok": True},
                }
            ),
            encoding="utf-8",
        )
    for bridge, state in (("feishu", feishu_state), ("wecom", wecom_state)):
        (tmp_path / "data" / f"{bridge}_heartbeat.json").write_text(
            json.dumps(
                {
                    "pid": live_pid,
                    "state": state,
                    "ts": time.time(),
                    "processing_msg_id": "",
                    "queue_depth": 0,
                }
            ),
            encoding="utf-8",
        )


def test_starting_delayed_reconcile_registers_real_success_receipt(tmp_path: Path) -> None:
    """starting + 四服务身份/进程/健康通过 → succeeded 回执、四屏障释放、不重复重启."""
    store, deployment, action = _make_starting_action(tmp_path)
    _write_delayed_verify_evidence(tmp_path, deployment)
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is not None

    result = sc.reconcile_starting_action(store, action.action_id)

    assert result["status"] == "succeeded", result
    final = store.read_action(action.action_id)
    assert final is not None
    assert final.status == "succeeded"
    assert final.verify_verdict == "confirmed_ok"
    assert "starting delayed verification confirmed_ok" in final.detail
    assert "未重复重启" in final.detail
    for service in ("web", "feishu", "learning", "wecom"):
        assert f"{service}[ok" in final.verify_evidence
        assert "health=ok" in final.verify_evidence
        assert store.barriers.blocked(service) is None
    # 只有一个动作记录：未派发新的 restart/worker，不改写 desired 代
    assert len(list(store.actions_dir.glob("*.json"))) == 1
    assert store.read().generation == deployment.generation
    audit_text = " ".join(
        p.read_text(encoding="utf-8")
        for p in (tmp_path / "data" / "audit").glob("*.jsonl")
    )
    assert "starting_reconcile_succeeded" in audit_text
    convergence = sc.compose_convergence_view(store)
    assert convergence["lagging"] == []
    assert convergence["effective_lagging"] == []
    for service in ("web", "feishu", "learning", "wecom"):
        assert convergence["services"][service]["converged"] is True


def test_starting_delayed_reconcile_pending_then_succeeds_when_health_recovers(
    tmp_path: Path,
) -> None:
    """健康未通过时保持 starting（不冒充成功），恢复后下一轮自动补齐回执."""
    store, deployment, action = _make_starting_action(tmp_path)
    _write_delayed_verify_evidence(tmp_path, deployment, feishu_state="reconnecting")

    first = sc.reconcile_starting_action(store, action.action_id)
    assert first["status"] == "pending"
    pending = store.read_action(action.action_id)
    assert pending is not None and pending.status == "starting"
    assert pending.verify_verdict == ""  # 未通过不写成功证据
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is not None

    _write_delayed_verify_evidence(tmp_path, deployment)
    results = sc.reconcile_starting_actions(store)
    assert [r["status"] for r in results] == ["succeeded"]
    final = store.read_action(action.action_id)
    assert final is not None and final.status == "succeeded"
    assert store.barriers.blocked("feishu") is None


def test_verify_acknowledge_accepts_starting_reobserve_and_auto_succeeds(
    tmp_path: Path,
) -> None:
    """现有核验接口支持 starting：reobserve 延迟核验通过即自动落 succeeded."""
    store, deployment, action = _make_starting_action(tmp_path)
    _write_delayed_verify_evidence(tmp_path, deployment)

    result = sc.acknowledge_verify(
        store,
        action_id=action.action_id,
        verdict="reobserve",
        evidence="延迟核验：四服务 manifest/心跳健康",
        reason="starting 超窗后服务已全部就绪",
        operator="test",
    )

    assert result["accepted"] is True, result
    assert result["status"] == "succeeded"
    assert result["evidence_verdict"] == "confirmed_ok"
    assert result["healthy"] == ["feishu", "learning", "web", "wecom"]
    final = store.read_action(action.action_id)
    assert final is not None and final.status == "succeeded"
    for service in ("web", "feishu", "learning", "wecom"):
        assert store.barriers.blocked(service) is None


def test_reconcile_cli_is_idempotent_and_reports_success(tmp_path: Path) -> None:
    store, deployment, action = _make_starting_action(tmp_path)
    _write_delayed_verify_evidence(tmp_path, deployment)
    assert sc.main(["reconcile", "--data-dir", str(store.data_dir), "--action-id", action.action_id]) == 0
    # 再次运行：动作已终态 → 跳过（幂等），不重复写回执
    raw_before = store.action_path(action.action_id).read_text(encoding="utf-8")
    assert sc.main(["reconcile", "--data-dir", str(store.data_dir), "--action-id", action.action_id]) == 0
    assert store.action_path(action.action_id).read_text(encoding="utf-8") == raw_before
