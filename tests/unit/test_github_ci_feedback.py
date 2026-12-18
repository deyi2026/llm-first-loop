"""PR #185: reject runner regressions early and retain required checks."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
EVIDENCE = JOBS["managed-premerge-evidence"]
CHECKS = ("security-scan", "test", "linux-installer", "ambient-env-gate")
SCAN = ROOT / "scripts/git_security_scan.sh"


def test_linux_probe_precedes_full_gate():
    steps = JOBS["test"]["steps"]
    probe = next(s for s in steps if s.get("id") == "linux_probe")
    (full,) = [s for s in steps if "bash scripts/ci_gate.sh" in s.get("run", "")]
    assert steps.index(probe) < steps.index(full)
    assert all("if" not in s and not s.get("continue-on-error") for s in (probe, full))
    assert full["shell"] == "bash"
    assert probe["run"].count(".py::test_") == 4
    assert "set -euo pipefail" in probe["run"]
    assert set(EVIDENCE["needs"]) == set(CHECKS)
    assert "always()" in EVIDENCE["if"]
    assert [
        s["run"].count("--bind-repo-blobs")
        for s in EVIDENCE["steps"]
        if "scripts/premerge_gate.py" in s.get("run", "")
    ] == [1, 1]


@pytest.mark.parametrize("result", ["failure", "skipped", "cancelled", "missing", "success"])
def test_evidence_root_cause_summary(tmp_path, result):
    summary = tmp_path / "summary"
    (step,) = [s for s in EVIDENCE["steps"] if "GITHUB_STEP_SUMMARY" in s.get("run", "")]
    needs = {k: {"result": "success"} for k in CHECKS}
    if result == "missing":
        del needs["test"]
    else:
        needs["test"]["result"] = result
    env = dict(os.environ, NEEDS_JSON=json.dumps(needs), GITHUB_STEP_SUMMARY=str(summary))
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    subprocess.run(["bash", "-euc", step["run"]], env=env, check=True, timeout=15)
    report = summary.read_text()
    assert f"| test | {result} |" in report
    assert ("先处理未通过" in report) == (result != "success")


@pytest.mark.parametrize(
    ("name", "content", "denied"),
    [
        ("safe folder/file.txt", b"plain text", False),
        ("safe.txt", b"", False),
        ("private.txt", b"sK-" + b"q" * 18, True),
        ("bytes.bin", b"sK-" + b"q" * 8 + b"\x00" + b"q" * 10, True),
        ("local.txt", b"/" + b"home/" + b"someone/f", True),
        ("address.txt", b"192." + b"168." + b"2.5", True),
        ("credentials.pem", b"", True),
        ("large.txt", None, True),
    ],
)
def test_tree_scan_rules(tmp_path, name, content, denied):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if content is not None else b"x" * (1024 * 1024 + 1))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-f", "--", name], cwd=tmp_path, check=True)
    for mode in ("--tree", "--staged"):
        result = subprocess.run(
            ["bash", str(SCAN), mode], cwd=tmp_path, timeout=15, text=True, capture_output=True
        )
        assert result.returncode == int(denied), (mode, name, result.stdout, result.stderr)
        if denied:
            assert name in result.stdout
