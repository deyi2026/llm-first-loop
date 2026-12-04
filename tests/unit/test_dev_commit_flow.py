"""Disposable Git shell integration: Host success/denial never touches real OS.

Only the TEST COPY of r9_commit.sh replaces the fixed Host executable with
an inert fake. Production code has no configurable Host-path override.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GRANT = "dev-commit-test-0123456789abcdef"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)


@pytest.fixture
def flow(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "feat/dev-flow")
    _git(repo, "config", "user.email", "flow@example.invalid")
    _git(repo, "config", "user.name", "Flow Test")
    scripts = repo / "scripts"
    scripts.mkdir()
    source = (ROOT / "scripts" / "r9_commit.sh").read_text()
    fixed = 'HOST_DEV_AUTH="/Library/Application Support/LFL-HostIssuer/bin/dev_commit_host_authority.py"'
    assert source.count(fixed) == 1
    source = source.replace(fixed, 'HOST_DEV_AUTH="scripts/fake_host_authority.py"')
    sudo = "/usr/bin/sudo -n -u _lfl_dual_witness /usr/bin/python3 -I -S"
    assert source.count(sudo) == 1
    source = source.replace(sudo, "bash scripts/fake_host.sh")
    _write(scripts / "r9_commit.sh", source)
    (scripts / "r9_probe_cleanup.sh").write_bytes(
        (ROOT / "scripts" / "r9_probe_cleanup.sh").read_bytes()
    )
    _write(scripts / "fake_host_authority.py", "# test-only inert placeholder\n")
    _write(
        scripts / "r9_commit_check.sh",
        '#!/usr/bin/env bash\necho CHECK >> "$FAKE_LOG"\nexit 0\n',
    )
    _write(
        scripts / "git_security_scan.sh",
        '#!/usr/bin/env bash\necho SCAN >> "$FAKE_LOG"\nexit 0\n',
    )
    _write(
        scripts / "ci_gate.sh",
        '#!/usr/bin/env bash\necho CI_CALLED >> "$FAKE_LOG"\nexit 99\n',
    )
    # The real R9 preflight, byte-identical to production: it only probes
    # ``<root>/data`` inside the PROBE checkout, so the fixture keeps the real
    # precondition instead of a stub that would silently weaken the chain.
    (scripts / "r9_webui_preflight.mjs").write_bytes(
        (ROOT / "scripts" / "r9_webui_preflight.mjs").read_bytes()
    )
    _write(
        scripts / "dev_gate.sh",
        '''#!/usr/bin/env bash
set -euo pipefail
[[ -z "${FAKE_GATE_FAIL:-}" ]] || exit 9
[[ -z "${LFL_PYTHON:-}" && -z "${PYTEST_ADDOPTS:-}" ]] || exit 17
while [[ "$#" -gt 0 ]]; do
  if [[ "$1" == --receipt ]]; then RECEIPT="$2"; fi
  shift
done
printf '%s\\n' '{"schema":"lfl.dev_gate.v1","status":"PASS"}' > "$RECEIPT"
echo DEV_GATE >> "$FAKE_LOG"
''',
    )
    _write(
        scripts / "fake_host.sh",
        '''#!/usr/bin/env bash
set -euo pipefail
echo HOST >> "$FAKE_LOG"
[[ -z "${FAKE_HOST_DENY:-}" ]] || exit 78
python3 -c '
import json,subprocess,sys,os
receipt=json.load(sys.stdin)
args=sys.argv[1:]
grant=args[args.index("--grant-id")+1]
tree=subprocess.check_output(["git","write-tree"],text=True).strip()
recovery = "--recovery-evidence-sha256" in args
if recovery:
    evidence=args[args.index("--recovery-evidence-sha256")+1]
    if receipt != {"schema":"lfl.r9_resume.v1","evidence_sha256":evidence,"release_qualified":False}:
        sys.exit(78)
elif receipt.get("status")!="PASS":
    sys.exit(78)
if os.environ.get("FAKE_HOST_BAD_REPLY"):
    tree="0"*40
if os.environ.get("FAKE_HOST_LOCAL_MAIN_DRIFT"):
    subprocess.run(["git", "update-ref", "-d", "refs/heads/main"], check=True)
print(json.dumps({"decision":"CONSUMED","grant_id":grant,"tree":tree,
                  **({"evidence_sha256": "0"*64 if os.environ.get("FAKE_HOST_BAD_EVIDENCE") else evidence} if recovery else {}),
                  "release_qualified":False}))
' "$@"
''',
    )
    _write(repo / "docs" / "design" / "approved.md", "# approved fixture\n")
    _write(repo / "feature.py", "value = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed")
    base = _git(repo, "rev-parse", "HEAD")
    # Local development is bound to the real local main, not a fetch ref.
    _git(repo, "branch", "main", base)
    _git(repo, "update-ref", "refs/remotes/origin/main", base)
    _write(repo / "feature.py", "value = 2\n")
    _git(repo, "add", "feature.py")
    return repo, base, tmp_path / "flow.log"


def _run(flow, *, options=None, allowlist="feature.py", extra_env=None):
    repo, base, log = flow
    args = [
        "--dev", "--goal", "GOAL-20261120-022593f7",
        "--req", "REQ-FLOW-004", "--base", base,
        "--design", "docs/design/approved.md",
        "--grant-id", GRANT, "feat(r9): local dev feature",
    ]
    if options is not None:
        args = options
    env = {
        **os.environ, "R9_STAGED_ALLOW": allowlist,
        # Keep the PROBE checkout next to the fixture repo (hermetic tmp_path)
        # instead of the operator's ~/.cache; the chain under test is identical.
        "R9_PROBE_ROOT": str(log.parent / "r9probe"),
        "FAKE_LOG": str(log), **(extra_env or {}),
    }
    result = subprocess.run(
        ["bash", "scripts/r9_commit.sh", *args],
        cwd=repo, capture_output=True, text=True,
        timeout=40, env=env,
    )
    events = log.read_text().splitlines() if log.exists() else []
    return result, events


@pytest.mark.parametrize("tracking", ["aligned", "missing", "diverged"])
def test_dev_commit_success_uses_probe_scan_gate_host_and_exact_tree(flow, tracking):
    repo, base, _ = flow
    if tracking == "missing":
        _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    elif tracking == "diverged":
        unrelated = _git(repo, "commit-tree", f"{base}^{{tree}}", "-m", "unrelated remote")
        _git(repo, "update-ref", "refs/remotes/origin/main", unrelated)
    assert _git(repo, "rev-parse", "refs/heads/main") == base
    tree = _git(repo, "write-tree")
    result, events = _run(flow)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "DEV_COMMIT_ONLY" in result.stdout
    assert events.count("CHECK") == 2
    assert "SCAN" in events and "DEV_GATE" in events and "HOST" in events
    assert "CI_CALLED" not in events
    assert events.index("SCAN") < events.index("DEV_GATE") < events.index("HOST")
    assert _git(repo, "rev-parse", "HEAD^{tree}") == tree
    assert _git(repo, "rev-list", "--count", "HEAD") == "2"
    assert len(_git(repo, "worktree", "list", "--porcelain").split("worktree ")) == 2


@pytest.mark.parametrize("failure,expected", [
    ({"FAKE_HOST_DENY": "1"}, "Host refused one-use grant"),
    ({"FAKE_HOST_BAD_REPLY": "1"}, "Host consumption response invalid"),
    ({"FAKE_GATE_FAIL": "1"}, ""),
])
def test_dev_failure_never_commits(flow, failure, expected):
    repo, _, _ = flow
    before = _git(repo, "write-tree")
    result, events = _run(flow, extra_env=failure)
    assert result.returncode != 0
    if expected:
        assert expected in result.stderr
    if "FAKE_GATE_FAIL" in failure:
        assert "HOST" not in events
    assert "CI_CALLED" not in events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"
    assert _git(repo, "write-tree") == before


@pytest.mark.parametrize("when", ["before_host", "after_host"])
def test_local_main_drift_refuses_commit_even_with_aligned_remote(flow, when):
    repo, base, _ = flow
    tree = _git(repo, "write-tree")
    env = {}
    if when == "before_host":
        _git(repo, "update-ref", "-d", "refs/heads/main")
    else:
        env["FAKE_HOST_LOCAL_MAIN_DRIFT"] = "1"
    result, events = _run(flow, extra_env=env)
    assert result.returncode == 78
    if when == "before_host":
        assert "base or staged worktree changed during incremental gate" in result.stderr
        assert "HOST" not in events
    else:
        assert "candidate changed after Host consumption" in result.stderr
        assert "HOST" in events
    assert "CI_CALLED" not in events
    assert _git(repo, "rev-parse", "refs/remotes/origin/main") == base
    assert _git(repo, "rev-parse", "HEAD") == base
    assert _git(repo, "write-tree") == tree


def test_allowlist_mismatch_denied_before_scan_or_lock(flow):
    repo, _, _ = flow
    result, events = _run(flow, allowlist="not-staged.py")
    assert result.returncode == 78
    assert "staged files do not exactly match allowlist" in result.stderr
    assert not events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_dirty_worktree_denied_before_host_consumption(flow):
    repo, _, _ = flow
    _write(repo / "feature.py", "value = 3\n")
    result, events = _run(flow)
    assert result.returncode == 78
    assert "staged tree not clean or changed" in result.stderr
    assert "HOST" not in events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_default_path_does_not_use_dev_shortcut(flow):
    repo, _, _ = flow
    result, events = _run(flow, options=["feat(r9): normal full gate"])
    assert result.returncode != 0
    # Normal path: the real preflight passes first, then ci_gate runs (and its
    # non-zero exit is what stops the commit). Both markers must be present.
    assert "[R9_WEBUI_PREFLIGHT_OK]" in result.stdout + result.stderr
    assert "CI_CALLED" in events
    assert "HOST" not in events and "DEV_GATE" not in events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_preflight_failure_blocks_ci_and_commit(flow):
    """预检失败必须让 ci_gate 一步都不执行（生产链是 ``&&``，不许降级）。"""
    repo, _, _ = flow
    # ``data`` 被普通文件占位 → 真实 preflight 的目录探针判 UNSAFE_PATH(78)。
    _write(repo / "data", "not a directory\n")
    _git(repo, "add", "data")
    result, events = _run(flow, options=["feat(r9): preflight must fail"],
                          allowlist="feature.py\ndata")
    assert result.returncode != 0
    assert "[R9_WEBUI_ENV_UNAVAILABLE]" in result.stdout + result.stderr
    assert "CI_CALLED" not in events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_production_gate_chain_keeps_preflight_as_hard_precondition():
    """派生 fixture 的上游：生产脚本里 preflight 与 ci_gate 必须是同一条 && 链。"""
    source = (ROOT / "scripts" / "r9_commit.sh").read_text()
    assert source.count("node scripts/r9_webui_preflight.mjs && bash scripts/ci_gate.sh") == 1
    assert "node scripts/r9_webui_preflight.mjs ||" not in source


def test_model_controlled_python_and_pytest_flags_cannot_skip_dev_gate(flow):
    repo, _, _ = flow
    result, events = _run(flow, extra_env={
        "LFL_PYTHON": "/bin/false", "PYTEST_ADDOPTS": "-k never",
    })
    assert result.returncode == 0, result.stderr + result.stdout
    assert "DEV_GATE" in events and "HOST" in events
    assert _git(repo, "rev-list", "--count", "HEAD") == "2"


def test_alternate_git_index_is_rejected_before_commit(flow):
    repo, _, _ = flow
    result, events = _run(flow, extra_env={"GIT_INDEX_FILE": "/tmp/untrusted-index"})
    assert result.returncode == 78
    assert "unsafe Git/shell environment: GIT_INDEX_FILE" in result.stderr
    assert not events
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def _resume_options(base):
    return ["--resume-r9", "--goal", "GOAL-20261120-022593f7", "--req", "REQ-FLOW-004",
            "--base", base, "--evidence-sha256", "e" * 64, "--grant-id", GRANT,
            "fix(r9): resume reviewed local candidate"]


def test_r9_resume_publishes_exact_tree_without_running_gate_again(flow):
    repo, base, _ = flow
    tree = _git(repo, "write-tree")
    result, events = _run(flow, options=_resume_options(base))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[R9_RESUME_LOCAL_ONLY]" in result.stdout
    assert _git(repo, "rev-parse", "HEAD^{tree}") == tree
    assert _git(repo, "rev-parse", "HEAD^") == base
    assert "SCAN" in events and "HOST" in events and "CHECK" in events
    assert "CI_CALLED" not in events and "DEV_GATE" not in events
    assert not (repo / ".git" / "r9_gate_last.json").exists()


@pytest.mark.parametrize("extra_env", [{"FAKE_HOST_DENY": "1"}, {"FAKE_HOST_BAD_EVIDENCE": "1"},
                                      {"FAKE_HOST_LOCAL_MAIN_DRIFT": "1"}])
def test_r9_resume_host_denial_or_drift_never_publishes(flow, extra_env):
    repo, base, _ = flow
    tree = _git(repo, "write-tree")
    result, events = _run(flow, options=_resume_options(base), extra_env=extra_env)
    assert result.returncode != 0
    assert "HOST" in events
    assert _git(repo, "rev-parse", "HEAD") == base
    assert _git(repo, "write-tree") == tree
    assert "CI_CALLED" not in events and "DEV_GATE" not in events
