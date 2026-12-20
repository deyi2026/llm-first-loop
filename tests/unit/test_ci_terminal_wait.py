"""CI terminal observation must never accept stale or caller-asserted success."""
from copy import deepcopy

import pytest

from scripts.ci_terminal_wait import observe
from scripts.premerge_host import HostHoldError

BASE = "a" * 40
HEAD = "b" * 40
PR = 42
WORKFLOWS = {1: ".github/workflows/ci.yml", 2: ".github/workflows/privacy.yml"}


def run(wid, *, base=BASE, status="completed", conclusion: str | None = "success", attempt=1):
    return {"workflow_id": wid, "path": WORKFLOWS[wid], "event": "pull_request", "head_sha": HEAD,
            "pull_requests": [{"number": PR, "head": {"sha": HEAD}, "base": {"sha": base}}],
            "status": status, "conclusion": conclusion, "run_number": 1, "run_attempt": attempt, "id": wid * 10 + attempt}


class Fake:
    def __init__(self, runs, base=BASE):
        self.runs = runs
        self.base = base

    def get(self, path):
        if path == f"pulls/{PR}":
            return {"state": "open", "base": {"ref": "main", "sha": self.base}, "head": {"sha": HEAD}}
        assert path.startswith("actions/runs?")
        return {"workflow_runs": deepcopy(self.runs), "total_count": len(self.runs)}


def test_terminal_reports_failure_as_terminal_not_merge_authority():
    result = observe(Fake([run(1), run(2, conclusion="failure")]), PR, BASE, HEAD, WORKFLOWS)
    assert result["state"] == "terminal"
    assert result["workflows"]["2"]["conclusion"] == "failure"
    assert "merge_authorized" not in result


def test_stale_base_and_missing_workflow_do_not_wake():
    assert observe(Fake([run(1), run(2, base="c" * 40)]), PR, BASE, HEAD, WORKFLOWS)["state"] == "pending"
    assert observe(Fake([run(1)]), PR, BASE, HEAD, WORKFLOWS)["state"] == "pending"


def test_new_attempt_in_progress_prevents_old_green_wake():
    result = observe(Fake([run(1), run(2), run(2, attempt=2, status="in_progress", conclusion=None)]), PR, BASE, HEAD, WORKFLOWS)
    assert result["state"] == "pending"


def test_advanced_pr_is_superseded_not_success():
    assert observe(Fake([], base="c" * 40), PR, BASE, HEAD, WORKFLOWS)["state"] == "superseded"


def test_missing_conclusion_fails_closed():
    with pytest.raises(HostHoldError):
        observe(Fake([run(1), run(2, conclusion=None)]), PR, BASE, HEAD, WORKFLOWS)


def test_policy_is_loaded_at_exact_base():
    import base64
    import json

    from scripts.ci_terminal_wait import load_workflows

    checks = [{"purpose": purpose, "workflow_id": 1, "workflow_path": WORKFLOWS[1]}
              for purpose in ("test", "security_scan", "managed_evidence", "privacy", "architecture")]

    class Policy:
        def get(self, path):
            assert path == f"contents/docs/governance/required-ci-checks.json?ref={BASE}"
            return {"content": base64.b64encode(json.dumps({"schema": "lfl.required_checks.v1", "checks": checks}).encode()).decode()}

    assert load_workflows(Policy(), BASE) == {1: WORKFLOWS[1]}
    checks.pop()
    with pytest.raises(HostHoldError):
        load_workflows(Policy(), BASE)


def test_malformed_association_and_wrong_workflow_do_not_wake():
    wrong = run(2)
    wrong["path"] = ".github/workflows/untrusted.yml"
    assert observe(Fake([run(1), wrong]), PR, BASE, HEAD, WORKFLOWS)["state"] == "pending"
    wrong = run(2)
    wrong["pull_requests"] = 1
    assert observe(Fake([run(1), wrong]), PR, BASE, HEAD, WORKFLOWS)["state"] == "pending"


@pytest.mark.parametrize("exit_code", [0, 1, 3])
def test_real_job_terminal_wakes_authorized_schedule_once(tmp_path, monkeypatch, exit_code):
    """Use actual process/registry/production predicate and the existing wake grant.

    A CI success, failure or HOLD is terminal, not a grant to merge. No real
    network/model call is needed for this integration test.
    """
    import subprocess
    import sys
    import threading
    import time

    from llm_loop.core import scheduler
    from llm_loop.core.run_context import current_session_id, current_workspace_root
    from llm_loop.core.trace_leak.ingress_token import (
        current_ingress_session_id,
        current_ingress_token,
        issue_ingress,
    )
    from llm_loop.factory import job_terminal_predicate
    from llm_loop.tools.builtin.job_registry import JobRegistry
    from llm_loop.tools.builtin.schedule import ScheduleTool

    registry = JobRegistry.instance()
    sid = f"ci-wake-{exit_code}"
    proc = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep(.15); raise SystemExit({exit_code})"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    job_id = registry.create(proc, "isolated CI terminal test", session_id=sid, workspace_root=str(tmp_path))
    registry.start_readers(job_id)
    monkeypatch.setitem(scheduler._EVENT_PREDICATES, "job_terminal", job_terminal_predicate)
    store = scheduler.ScheduleStore(tmp_path / "schedule.json")
    bindings = [(current_session_id, sid), (current_workspace_root, str(tmp_path)),
                (current_ingress_session_id, sid), (current_ingress_token, issue_ingress("web"))]
    tokens = [(var, var.set(value)) for var, value in bindings]
    try:
        result = ScheduleTool(store=store).execute(message="Inspect exact CI terminal result; no merge authority",
                                                  after=60, wake=True, event_predicate="job_terminal", predicate_ref=job_id)
    finally:
        for var, token in reversed(tokens):
            var.reset(token)
    assert result.status.value == "success", result.content
    entry = store.list()[0]
    assert entry["session_id"] == sid and store.wake_grant(entry["sid"]) is not None
    deadline = time.monotonic() + 5
    claimed = []
    while time.monotonic() < deadline:
        claimed = store.claim_due("ci-test-worker")
        if claimed:
            break
        time.sleep(.02)
    assert [item.sid for item in claimed] == [entry["sid"]]
    assert store.list()[0]["event_won"] == "event"
    snap = registry.snapshot(job_id, session_id=sid)
    assert snap and snap["exit_code"] == exit_code
    # The watcher can finish just before either pipe reader sees EOF.
    readers = {f"job-{job_id}-{tag}" for tag in ("stdout", "stderr")}
    for thread in threading.enumerate():
        if thread.name in readers:
            thread.join(timeout=2)
            assert not thread.is_alive(), thread.name
    settled = registry.snapshot(job_id, session_id=sid)
    assert settled and settled["output"] == []
    store.mark_triggered(entry["sid"], owner="ci-test-worker")
    assert store.claim_due("ci-test-worker-2") == []


def test_direct_script_execution_self_roots_imports(tmp_path):
    """`python3 <root>/scripts/ci_terminal_wait.py` imports from its own tree.

    The production ci_wait command pins the absolute script path (trusted
    running tree); sys.path[0] is then the script dir, so the companion
    import must self-root instead of relying on the caller's cwd or
    PYTHONPATH. Prove the module loads and argparse runs from an unrelated
    cwd (exit 2 = usage error for missing --base/--head; a failed import
    would exit 1 with ModuleNotFoundError).
    """
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "ci_terminal_wait.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--repo", "owner/repo", "--pr", "1"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
    assert "ModuleNotFoundError" not in proc.stderr
    assert "usage:" in proc.stderr


def test_observer_entry_fails_closed_when_absent(monkeypatch, tmp_path):
    import llm_loop
    from llm_loop.web import coordinator_ci

    monkeypatch.setattr(llm_loop, "__file__", str(tmp_path / "nowhere" / "llm_loop" / "__init__.py"))
    with pytest.raises(ValueError, match="observer_entry_missing"):
        coordinator_ci._observer_entry()
