#!/usr/bin/env python3
"""B1 measurement: one bounded full-tree pyright wallclock run (NOT a gate).

Non-gate measurement tool (test-governance lane-757daa96, Owner-approved B1).
- start_new_session process group + killpg reaping (same pattern as
  check_static_diagnostics.py, incl. the 22:34 P0 fix semantics).
- os.nice(15) in the child: yields CPU to production services / any in-flight
  R9 candidate work on this host.
- Bounded budget (default 2400s): on expiry the whole group is killed and the
  fact is recorded as status=exceeded. Never retried in a loop; never labelled
  PASS. Output: .cache/pyright_wallclock_measurement.json
"""
from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

BUDGET_S = int(os.environ.get("PYRIGHT_MEASURE_BUDGET_S", "2400"))
NICE = int(os.environ.get("PYRIGHT_MEASURE_NICE", "15"))
OUT = Path(".cache/pyright_wallclock_measurement.json")
ROOT = Path(__file__).resolve().parent.parent


def _wait_group_gone(pgid: int, timeout_s: float = 10.0) -> bool:
    """轮询进程组直到成员被回收/不可 signal（True）或超时（False）。

    PermissionError（沙箱内 killpg 探测被 EPERM 拒绝）与
    check_static_diagnostics.py::_wait_group_gone 同语义：组已不可 signal，
    按 init 收割中处理、不再等待。2026-12-15 2400s 实测即因本分支未捕获
    PermissionError 而在 cleanup 崩溃、丢失测量事实。
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return True
        time.sleep(0.2)
    return False


def _reap(pgid: int) -> str:
    """SIGTERM → 等待回收 → SIGKILL 兜底；返回可落盘的收割事实，不向外抛 EPERM。"""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return "group_gone"
        except PermissionError:
            return "permission_denied"
        if _wait_group_gone(pgid, timeout_s=10.0):
            return "reaped"
    return "still_alive"


def _resolve_pyright() -> Path:
    """worktree/.venv first, fall back to main checkout .venv (ci_gate.sh:44 pattern)."""
    candidates = []
    env_bin = os.environ.get("PYRIGHT_MEASURE_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    candidates.append(ROOT / ".venv" / "bin" / "pyright")
    wt_out = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True, text=True, cwd=ROOT,
    ).stdout.splitlines()
    if wt_out:
        candidates.append(Path(wt_out[0].removeprefix("worktree ")) / ".venv" / "bin" / "pyright")
    for c in candidates:
        if c.is_file():
            return c
    raise SystemExit("pyright binary not found; set PYRIGHT_MEASURE_BIN")


def main() -> int:
    pyright = _resolve_pyright()
    argv = [str(pyright), "--outputjson", str(ROOT / "src")]
    started = time.monotonic()
    result: dict = {"argv": argv[1:], "budget_s": BUDGET_S, "nice": NICE}
    proc = subprocess.Popen(
        argv,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        preexec_fn=lambda: os.nice(NICE),
        text=True,
    )
    pgid = os.getpgid(proc.pid)
    try:
        stdout, stderr = proc.communicate(timeout=BUDGET_S)
        wall = time.monotonic() - started
        result["status"] = "completed"
        result["wallclock_s"] = round(wall, 1)
        result["returncode"] = proc.returncode
        try:
            summary = json.loads(stdout).get("summary", {})
            result["summary"] = summary
        except (ValueError, TypeError):
            result["summary_parse"] = "failed"
            result["stdout_head"] = stdout[:500]
    except subprocess.TimeoutExpired:
        wall = time.monotonic() - started
        # 收割结果作为事实落盘：EPERM 等异常不得在 cleanup 崩溃、丢失本次测量。
        try:
            result["reap_status"] = _reap(pgid)
        except OSError as exc:
            result["reap_status"] = f"error:{type(exc).__name__}"
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=10)
        result["status"] = "exceeded_budget"
        result["wallclock_s"] = round(wall, 1)
        result["note"] = f"killed at budget {BUDGET_S}s; fact retained, not PASS"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
