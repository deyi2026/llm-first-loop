"""PR #185: reject runner regressions early and retain required checks."""

import json
import os
import runpy
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
EVIDENCE = JOBS["managed-premerge-evidence"]
CHECKS = ("security-scan", "test", "linux-installer", "ambient-env-gate")
SCAN = ROOT / "scripts/git_security_scan.sh"


def test_linux_probe_precedes_serial_gate():
    steps = JOBS["gate-parts"]["steps"]
    probe = next(s for s in steps if s.get("id") == "linux_probe")
    (full,) = [s for s in steps if "bash scripts/ci_gate.sh" in s.get("run", "")]
    assert steps.index(probe) < steps.index(full)
    assert probe["if"] == "matrix.part == 'serial'"
    assert "if" not in full and not any(s.get("continue-on-error") for s in (probe, full))
    assert 'bash scripts/ci_gate.sh "--ci-$PART"' in full["run"]
    assert full["env"]["PART"] == "${{ matrix.part }}"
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


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", "", "success"])
def test_required_gate_needs_all_parts(result):
    parts = JOBS["gate-parts"]
    assert parts["strategy"]["matrix"] == {"part": ["serial", "parallel-0", "parallel-1", "parallel-2"]}
    assert "if" not in parts and not parts.get("continue-on-error")
    required = JOBS["test"]
    assert required["name"] == "门禁（pytest + ruff + pyright）"
    assert required["needs"] == "gate-parts" and required["if"] == "always()"
    (step,) = required["steps"]
    assert step["env"]["RESULT"] == "${{ needs.gate-parts.result }}"
    assert not step.get("continue-on-error") and "if" not in step
    proc = subprocess.run(["bash", "-euc", step["run"]], env=dict(os.environ, RESULT=result))
    assert (proc.returncode == 0) == (result == "success")


def test_shards_partition_real_pytest_selection(tmp_path):
    """Use a tiny external suite to cover marker exclusion and xdist propagation."""
    sample = tmp_path / "test_example.py"
    sample.write_text(
        "import pytest\n"
        + "".join(f"def test_item_{i}(): pass\n" for i in range(30))
        + "@pytest.mark.serial_perf\ndef test_perf(): pytest.fail()\n"
        + "@pytest.mark.serial_signal\ndef test_signal(): pytest.fail()\n"
        + "@pytest.mark.real_llm\ndef test_provider(): pytest.fail()\n"
    )
    seen = []
    for i in range(3):
        report = tmp_path / f"shard-{i}.xml"
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "scripts.ci_shard", f"--ci-shard={i}",
             "--rootdir", str(tmp_path), "--junitxml", str(report),
             "--dist", "worksteal", "-n", "2", "-q", "-m",
             "not real_llm and not serial_perf and not serial_signal", str(sample)],
            cwd=ROOT, capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        cases = ET.parse(report).findall(".//testcase")
        assert cases and not any(list(c) for c in cases)
        seen.extend(c.attrib["name"] for c in cases)
    assert sorted(seen) == sorted(f"test_item_{i}" for i in range(30))


def test_actual_gate_serial_and_parallel_commands_partition_full(tmp_path):
    """Drive the actual shell dispatcher using the existing R9 command recorder."""
    helper = runpy.run_path(str(Path(__file__).with_name("test_ci_gate_conclusion_line.py")))
    recorder = helper["_FAKE_PYTHON"].replace('*"-c"*)', '"-c "*)').replace(
        '*"pytest"*)', '*"pytest"*)\n    echo "TEST_ARGS: $*"'
    )

    def calls(mode):
        result = helper["_run_gate"](
            tmp_path / mode, "R9 pyright status=complete", python_script=recorder, mode=mode,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return [line for line in result.stdout.splitlines() if line.startswith("TEST_ARGS:")]

    full = calls("full")
    serial = calls("--ci-serial")
    assert len(serial) == 3 and all("--dist" not in line for line in serial)
    assert full[:-1] == serial and "--dist worksteal" in full[-1]
    selector = " -m not real_llm and not serial_signal and not serial_perf --junitxml="
    assert selector in full[-1]
    for i in range(3):
        (part,) = calls(f"--ci-parallel-{i}")
        assert selector in part and f"--ci-shard={i} --dist worksteal" in part
