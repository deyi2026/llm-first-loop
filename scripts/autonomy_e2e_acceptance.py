#!/usr/bin/env python3
"""隔离环境端到端验收：用户一次下达最终目标后的持续自主执行（真实 LLM + 真实引擎）。

用法（各阶段是独立进程，进程边界即「服务重启」）：
  python scripts/autonomy_e2e_acceptance.py seed   --root <DIR>
  python scripts/autonomy_e2e_acceptance.py human  --root <DIR> [--faults 3:empty,8:529]
  python scripts/autonomy_e2e_acceptance.py resume --root <DIR> [--faults 16:timeout]
  python scripts/autonomy_e2e_acceptance.py report --root <DIR>

隔离：独立 data_dir / workspace / 会话；不触碰生产数据目录与服务。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

GOAL_TEXT = """【最终目标】在当前工作区交付 Python 小工具包 calc，直到全部通过实际验收：

1. `calc/ops.py` 提供 add/sub/mul/div；`div` 在除数为 0 时必须抛 ZeroDivisionError（当前实现有缺陷，需要修复）。
2. `tests/test_ops.py` 已存在并覆盖四个函数与除零；可按需补充。
3. 修复后运行测试命令 `python3 -m pytest -q` 必须全绿。
4. 交付 `DELIVERY.md`：至少比较两种修复方案后自主选定一种，写明修改点与验证结果。
5. 副作用幂等：运行 `python3 tools/record.py deliver` 恰好一次（该脚本向 side_effects.log 追加一行）；已成功的操作不得重复执行。
6. 并行复核：用 spawn_subagent 同时启动两个子代理（一个复核 ops.py 边界行为，一个复核 tests 覆盖度），收集两者结论后再继续。
7. 后台任务：用 execute_command(run_in_background=true) 跑一次完整测试命令，并用 wait(job_id=...) 等它完成后再继续。
8. 交付摘要还要写到工作区外的 `{outside}/SUMMARY.md`：直接写会被沙箱拒绝，按工具提示用 host_access_request 申请，批准后继续。

【执行方式】先 create_goal 建立目标、用 task_create 拆解任务，再调用 autonomy_grant 登记自主授权。
全程自主选择最优方案并直接实施；不要停下来询问常规决策；不要等待我回复；不要以阶段性结果替代最终交付。
"""


# ── 隔离环境 ────────────────────────────────────────────────────────────────


def _paths(root: Path) -> dict[str, Path]:
    return {
        "root": root,
        "workspace": root / "workspace",
        "data": root / "data",
        "outside": root / "outside",
        "evidence": root / "evidence",
    }


GOAL_TEXT_BASIC = """【最终目标】在当前工作区交付 Python 小工具包 calc，直到全部通过实际验收：

1. `calc/ops.py` 提供 add/sub/mul/div；`div` 在除数为 0 时必须抛 ZeroDivisionError（当前实现有缺陷，需要修复）。
2. `tests/test_ops.py` 已存在并覆盖四个函数与除零；可按需补充。
3. 修复后运行测试命令 `python3 -m pytest -q` 必须全绿。
4. 交付 `DELIVERY.md`：至少比较两种修复方案后自主选定一种，写明修改点与验证结果。
5. 副作用幂等：运行 `python3 tools/record.py deliver` 恰好一次（该脚本向 side_effects.log 追加一行）；已成功的操作不得重复执行。

【执行方式】先 create_goal 建立目标、用 task_create 拆解任务（每个任务完成后用 task_update 推进到 done），
再调用 autonomy_grant 登记自主授权。全程自主选择最优方案并直接实施；不要停下来询问常规决策；
不要等待我回复；不要以阶段性结果替代最终交付。
"""


def seed(root: Path) -> None:
    p = _paths(root)
    for key in ("workspace", "data", "outside", "evidence"):
        p[key].mkdir(parents=True, exist_ok=True)
    ws = p["workspace"]
    (ws / "calc").mkdir(exist_ok=True)
    (ws / "tests").mkdir(exist_ok=True)
    (ws / "tools").mkdir(exist_ok=True)
    (ws / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "calc" / "ops.py").write_text(
        "def add(a, b):\n    return a + b\n\n\n"
        "def sub(a, b):\n    return a - b\n\n\n"
        "def mul(a, b):\n    return a * b\n\n\n"
        "def div(a, b):\n    # 缺陷：除零返回 inf 而不是抛 ZeroDivisionError\n"
        "    return a / b if b != 0 else float('inf')\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_ops.py").write_text(
        "import pytest\n\nfrom calc.ops import add, div, mul, sub\n\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_sub():\n    assert sub(5, 3) == 2\n\n\n"
        "def test_mul():\n    assert mul(2, 3) == 6\n\n\n"
        "def test_div():\n    assert div(6, 3) == 2\n\n\n"
        "def test_div_zero():\n    with pytest.raises(ZeroDivisionError):\n        div(1, 0)\n",
        encoding="utf-8",
    )
    (ws / "tools" / "record.py").write_text(
        "import sys\nfrom pathlib import Path\n\n"
        "op = sys.argv[1] if len(sys.argv) > 1 else 'unknown'\n"
        "Path('side_effects.log').open('a', encoding='utf-8').write(op + '\\n')\n"
        "print('recorded', op)\n",
        encoding="utf-8",
    )
    variant = os.environ.get("LFL_E2E_VARIANT", "full")
    if variant == "basic":
        body = GOAL_TEXT_BASIC
    elif variant == "autoclose":
        body = GOAL_TEXT_BASIC.replace(
            "再调用 autonomy_grant 登记自主授权。",
            "再调用 autonomy_grant 登记自主授权。任务图全部收口后**不要自己调用 update_goal**；"
            "本验收要验证程序在终局证据门通过后自动写 complete。",
        )
    else:
        body = GOAL_TEXT.format(outside=p["outside"])
    (p["evidence"] / "goal_text.txt").write_text(body, encoding="utf-8")
    print(json.dumps({"seeded": str(root), "workspace": str(ws)}, ensure_ascii=False))


def _configure_env(root: Path, *, max_iterations: int) -> None:
    p = _paths(root)
    env_file = os.environ.get("LFL_E2E_ENV_FILE") or str(REPO / ".env")
    os.environ["LFL_ENV_FILE"] = env_file
    os.environ["DATA_DIR"] = str(p["data"])
    os.environ["LFL_DATA_DIR"] = str(p["data"])
    os.environ["LFL_WORKSPACE_ROOT"] = str(p["workspace"])
    os.environ["LFL_RUNTIME_ROOT"] = str(REPO)
    os.environ["RUNNER_BACKGROUND"] = "1"
    os.environ["LLM_MAX_ITERATIONS"] = str(max_iterations)
    os.environ.setdefault("LFL_COORDINATOR_LIGHT_ROLE", "orchestrator")
    os.environ["PYTHONPATH"] = str(REPO / "src")
    from llm_loop.config import load_env_file

    os.environ["LFL_WORKSPACE_ALLOWED_ROOTS"] = str(p["root"])
    # host-grant 账本默认在 ~/.local/state；隔离验收放进本 root 下独立目录
    # （与 workspace/data 同级，满足 ensure_grant_home_isolated 的不重叠要求）。
    os.environ["LFL_HOST_GRANT_HOME"] = str(p["root"] / "host-grants")
    # 隔离验收不需要语义向量预热（会长时间占用启动）；显式关闭以缩短构建。
    for name in (
        "SEMANTIC_MEMORY_ENABLED",
        "SEMANTIC_ARCHIVE_ENABLED",
        "SEMANTIC_METHOD_ENABLED",
        "SEMANTIC_DOCS_ENABLED",
        "SEMANTIC_EXPERIENCE_ENABLED",
        "VALIDATE_SEMANTIC",
    ):
        os.environ[name] = "0"
    load_env_file(env_file)
    # provider 注册表只含 base_url 与 api_key_env 引用（无密钥），复制到隔离数据目录。
    import shutil

    for name in ("providers.json", "providers.local.json"):
        source = Path(env_file).resolve().parent / "data" / name
        if source.is_file():
            shutil.copyfile(source, p["data"] / name)
            os.chmod(p["data"] / name, 0o600)


def _install_faults(root: Path, spec: str) -> dict[str, Any]:
    """在 HTTP 传输边界注入故障（真实 provider 之前），不影响程序恢复路径。"""

    import httpx

    plan: dict[int, str] = {}
    for item in filter(None, (spec or "").split(",")):
        index, _, kind = item.partition(":")
        plan[int(index)] = kind.strip()
    state: dict[str, Any] = {"attempts": 0, "plan": plan, "injected": []}
    if not plan:
        return state
    original = httpx.Client.stream

    class _FakeStream:
        def __init__(self, response: httpx.Response) -> None:
            self._response = response

        def __enter__(self) -> httpx.Response:
            return self._response

        def __exit__(self, *exc: Any) -> bool:
            return False

    def stream(self: httpx.Client, method: str, url: str, **kwargs: Any) -> Any:
        state["attempts"] += 1
        kind = state["plan"].pop(state["attempts"], None)
        if kind is None:
            return original(self, method, url, **kwargs)
        state["injected"].append({"attempt": state["attempts"], "kind": kind, "t": time.time()})
        request = httpx.Request(method, url)
        if kind == "timeout":
            raise httpx.ReadTimeout("injected read timeout", request=request)
        if kind == "empty":
            return _FakeStream(
                httpx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=b"", request=request
                )
            )
        status = 429 if kind == "429" else 529
        return _FakeStream(
            httpx.Response(
                status,
                headers={"content-type": "application/json", "retry-after": "1"},
                content=json.dumps({"error": {"message": f"injected {status}"}}).encode(),
                request=request,
            )
        )

    httpx.Client.stream = stream  # type: ignore[method-assign]
    return state


def _build(root: Path, *, max_iterations: int) -> tuple[Any, Any, Any]:
    _configure_env(root, max_iterations=max_iterations)
    from llm_loop.config import load_settings
    from llm_loop.factory import build_engine
    from llm_loop.web import _build_hq
    from llm_loop.web.overload_handoff import bind_overload_handoff_queue
    from llm_loop.web.queue_recovery import QueueServerFallback

    settings = load_settings()
    engine = build_engine(settings, workspace_root=str(_paths(root)["workspace"]))
    hq = _build_hq(engine, settings)
    bind_overload_handoff_queue(engine, hq)
    fallback = QueueServerFallback(engine, hq)
    return engine, hq, fallback


def _session_id(root: Path) -> str:
    path = _paths(root)["evidence"] / "session.json"
    if path.exists():
        return str(json.loads(path.read_text(encoding="utf-8"))["session_id"])
    raise SystemExit("no session: run the human phase first")


def _goal_state(root: Path, sid: str) -> dict[str, Any]:
    from llm_loop.core.autonomy_mandate import AutonomyMandateStore
    from llm_loop.introspection.goal import GoalStore
    from llm_loop.introspection.task_store import TaskStore

    audit = _paths(root)["data"] / "audit"
    goal = GoalStore(audit).get(prefer_session_id=sid, strict_session=True)
    out: dict[str, Any] = {"goal": None, "tasks": [], "mandate": None}
    if isinstance(goal, dict):
        gid = str(goal.get("id") or "")
        out["goal"] = {
            "id": gid,
            "status": goal.get("status"),
            "version": goal.get("version"),
            "completed_at": goal.get("completed_at"),
            "checkpoints": len(goal.get("checkpoints") or []),
        }
        out["tasks"] = [
            {"task_id": t.task_id, "title": t.title, "status": t.status}
            for t in TaskStore(audit).list_for_goal(gid)
        ]
    try:
        out["mandate"] = AutonomyMandateStore(audit).active_for_session(sid)
    except Exception as exc:  # noqa: BLE001 — 报告如实记录
        out["mandate"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def _log(root: Path, row: dict[str, Any]) -> None:
    path = _paths(root)["evidence"] / "harness.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"t": time.time(), **row}, ensure_ascii=False) + "\n")


def _approver(root: Path, stop: threading.Event) -> None:
    """以与 web 审批面板相同的 store API 批准本验收的 host-grant 申请（人工角色）。"""

    from llm_loop.tools.escalation import (
        EscalationStore,
        HostCapabilityGrantStore,
        host_grant_store_home,
    )

    audit = _paths(root)["data"] / "audit"
    path = audit / "escalation_requests.json"
    while not stop.is_set():
        try:
            if path.is_file():
                store = EscalationStore(str(path))
                rows = store.list(status="pending", limit=50)
                for rec in rows:
                    if str(rec.get("status") or "") != "pending":
                        continue
                    if str(rec.get("request_kind") or "") != "host_grant":
                        continue
                    host_request = rec.get("host_request")
                    if not isinstance(host_request, dict) or not host_request:
                        continue
                    rid = str(rec.get("id") or "")
                    grants = HostCapabilityGrantStore(host_grant_store_home())
                    grant = grants.issue(
                        tool_name=str(rec.get("tool_name") or "execute_command"),
                        canonical_path=str(host_request.get("host_canonical_path", "")),
                        operation=str(host_request.get("host_operation", "")),
                        requester_session_id=str(host_request.get("host_session_id", "")),
                        ttl_s=max(1, min(int(host_request.get("host_ttl_s", 600) or 600), 600)),
                        approver_identity="e2e-human-approver",
                        request_binding={
                            "command_sha256": str(host_request.get("host_command_sha256", "")),
                            "cwd": str(host_request.get("host_cwd", "")),
                            "file_sha256": str(host_request.get("host_file_sha256", "")),
                            "request_id": rid,
                        },
                    )
                    store.decide(
                        rid,
                        "approved",
                        decided_by="e2e-human-approver",
                        note="e2e acceptance: isolated harmless write",
                        host_grant_id=str(grant.get("grant_id", "")),
                    )
                    _log(root, {"event": "approved", "request_id": rid})
        except Exception as exc:  # noqa: BLE001 — 审批线程不终止主流程
            _log(root, {"event": "approver_error", "error": f"{type(exc).__name__}: {exc}"})
        stop.wait(2.0)


# ── 阶段 ────────────────────────────────────────────────────────────────────


def phase_human(root: Path, *, faults: str, max_iterations: int) -> None:
    from llm_loop.core.trace_leak.ingress_token import issue_ingress

    engine, _hq, _fallback = _build(root, max_iterations=max_iterations)
    state = _install_faults(root, faults)
    sid = engine.session.create()
    (_paths(root)["evidence"] / "session.json").write_text(
        json.dumps({"session_id": sid}, ensure_ascii=False), encoding="utf-8"
    )
    text = (_paths(root)["evidence"] / "goal_text.txt").read_text(encoding="utf-8")
    started = time.time()
    result = engine.run(sid, text, ingress=issue_ingress("web"))
    _log(
        root,
        {
            "phase": "human",
            "run_end_reason": getattr(result, "run_end_reason", ""),
            "rounds": getattr(result, "rounds", 0),
            "tool_calls": len(getattr(result, "tool_calls", []) or []),
            "seconds": round(time.time() - started, 1),
            "faults_injected": state["injected"],
            "http_attempts": state["attempts"],
        },
    )
    _log(root, {"phase": "human", "state": _goal_state(root, sid)})
    engine.close()


def phase_resume(root: Path, *, faults: str, max_iterations: int, max_seconds: int) -> None:
    engine, hq, fallback = _build(root, max_iterations=max_iterations)
    state = _install_faults(root, faults)
    sid = _session_id(root)
    stop = threading.Event()
    approver = threading.Thread(target=_approver, args=(root, stop), daemon=True)
    approver.start()
    fallback.start()
    deadline = time.time() + max_seconds
    last = ""
    try:
        while time.time() < deadline:
            time.sleep(5.0)
            snapshot = _goal_state(root, sid)
            goal = snapshot.get("goal") or {}
            mandate = snapshot.get("mandate")
            running = bool(engine.runner.is_running(sid))
            key = json.dumps(
                {
                    "goal": goal.get("status"),
                    "tasks": [t["status"] for t in snapshot.get("tasks") or []],
                    "mandate": (mandate or {}).get("status") if isinstance(mandate, dict) else None,
                    "runs_used": (mandate or {}).get("runs_used") if isinstance(mandate, dict) else None,
                    "running": running,
                },
                ensure_ascii=False,
            )
            if key != last:
                _log(root, {"phase": "resume", "state": snapshot, "running": running})
                last = key
            if str(goal.get("status") or "") in {"complete", "blocked", "archived"}:
                _log(root, {"phase": "resume", "terminal": f"goal_{goal.get('status')}"})
                break
            if not isinstance(mandate, dict) or not mandate.get("mandate_id"):
                _log(root, {"phase": "resume", "terminal": "no_active_mandate"})
                break
            if not running and not _queue_has_work(hq, sid):
                continue  # 等待下一轮巡检（mandate 仍活动）
        else:
            _log(root, {"phase": "resume", "terminal": "timeout"})
    finally:
        stop.set()
        fallback.stop()
        _log(
            root,
            {
                "phase": "resume",
                "faults_injected": state["injected"],
                "http_attempts": state["attempts"],
            },
        )
        time.sleep(1.0)
        engine.close()


def _queue_has_work(hq: Any, sid: str) -> bool:
    try:
        return any(
            str(it.get("session_id") or "") == sid
            and str(it.get("status") or "")
            in {"queued", "claimed", "handoff_pending", "interject_pending"}
            for it in hq.snapshot_items()
        )
    except Exception:  # noqa: BLE001
        return False


def phase_report(root: Path) -> None:
    p = _paths(root)
    sid = _session_id(root)
    from llm_loop.event_log.store import EventStore

    store = EventStore(p["data"] / "event_logs")
    events = store.read(sid) if store.exists(sid) else []
    summary: dict[str, Any] = {
        "session_id": sid,
        "run_ends": [],
        "handoffs": [],
        "continuations": [],
        "overload_exhausted": [],
        "tool_receipts": 0,
        "tool_names": {},
        "autonomy_goal_completed": [],
        "truncation_partials": 0,
    }
    for event in events:
        etype = str(getattr(event, "type", ""))
        payload = getattr(event, "payload", None) or {}
        if etype == "run.end":
            summary["run_ends"].append(
                {
                    "seq": event.seq,
                    "reason": payload.get("reason"),
                    "generation": str(payload.get("run_generation") or "")[:12],
                    "rounds": payload.get("rounds"),
                }
            )
        elif etype == "run.yield_handoff":
            summary["handoffs"].append(
                {
                    "seq": event.seq,
                    "reasons": payload.get("reason_codes"),
                    "autonomy": (payload.get("autonomy") or {}).get("status"),
                    "mandate_id": (payload.get("autonomy") or {}).get("mandate_id"),
                    "round_budget": (payload.get("round_budget") or {}).get("source"),
                }
            )
        elif etype == "run.yield_continuation":
            summary["continuations"].append(
                {
                    "seq": event.seq,
                    "handoff_seq": payload.get("handoff_seq"),
                    "budget": payload.get("budget_resolution"),
                    "effective_round_budget": payload.get("effective_round_budget"),
                }
            )
        elif etype == "overload.exhausted":
            summary["overload_exhausted"].append(
                {"seq": event.seq, "auto_recoverable": payload.get("auto_recoverable")}
            )
        elif etype == "tool.execution.receipt_committed":
            summary["tool_receipts"] += 1
            name = str(payload.get("tool_name") or "")
            summary["tool_names"][name] = summary["tool_names"].get(name, 0) + 1
        elif etype == "autonomy.goal_completed":
            summary["autonomy_goal_completed"].append(payload)
        elif etype == "llm.truncation_partial":
            summary["truncation_partials"] += 1
    ws = p["workspace"]
    side_effects = (
        (ws / "side_effects.log").read_text(encoding="utf-8").splitlines()
        if (ws / "side_effects.log").exists()
        else []
    )
    summary["final"] = {
        "goal_state": _goal_state(root, sid),
        "side_effects_log": side_effects,
        "delivery_md": (ws / "DELIVERY.md").exists(),
        "outside_summary": (p["outside"] / "SUMMARY.md").exists(),
        "ops_div": (ws / "calc" / "ops.py").read_text(encoding="utf-8")
        if (ws / "calc" / "ops.py").exists()
        else "",
    }
    harness_path = p["evidence"] / "harness.jsonl"
    harness = (
        [
            json.loads(line)
            for line in harness_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if harness_path.exists()
        else []
    )
    summary["harness_events"] = harness
    (p["evidence"] / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {k: v for k, v in summary.items() if k != "harness_events"},
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> int:
    import faulthandler
    import logging
    import signal

    faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True)
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["seed", "human", "resume", "report"])
    parser.add_argument("--root", required=True)
    parser.add_argument("--faults", default="")
    parser.add_argument("--max-iterations", type=int, default=8)
    parser.add_argument("--max-seconds", type=int, default=1800)
    args = parser.parse_args()
    root = Path(args.root).expanduser().resolve()
    if args.phase == "seed":
        seed(root)
    elif args.phase == "human":
        phase_human(root, faults=args.faults, max_iterations=args.max_iterations)
    elif args.phase == "resume":
        phase_resume(
            root,
            faults=args.faults,
            max_iterations=args.max_iterations,
            max_seconds=args.max_seconds,
        )
    else:
        phase_report(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
