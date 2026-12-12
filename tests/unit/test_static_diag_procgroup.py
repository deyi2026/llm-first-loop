"""_run_owned_group 进程组守护 RED/GREEN（Owner 2026-12-12 22:34 CPU 孤儿治理）.

背景（Owner 宿主实证）：check_static_diagnostics 的 subprocess.run(timeout=900) 超时
只收割 Python 包装器，node 后代（pyright --outputjson）以 PPID=1 孤儿存活（本机实测
3 个残留合计 299% CPU / 7.4GiB RSS）。本文件用真实的 Python→子→孙三代进程链验证
修复后的守护形态：超时/取消时精确收割自己的全部后代（无残留），并行其他进程组
不被误杀，正常退出零信号。
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from scripts import check_static_diagnostics as gate


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _wait_dead(pid: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


# 父进程：spawn 一个真实孙进程（sleep 30），把 (父pid, 孙pid) 写入 PIDFILE，再长睡。
_GRANDCHILD_SCRIPT = textwrap.dedent(
    """
    import os, subprocess, sys, time
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    with open(os.environ["PIDFILE"], "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {p.pid}")
    time.sleep(30)
    """
).strip()


def test_timeout_reaps_own_descendants(tmp_path: Path) -> None:
    """GREEN：超时收割后父与孙全部退出（无 PPID=1 孤儿残留）。"""
    pidfile = tmp_path / "pids.txt"
    env = {**os.environ, "PIDFILE": str(pidfile)}
    with pytest.raises(subprocess.TimeoutExpired):
        gate._run_owned_group(
            [sys.executable, "-c", _GRANDCHILD_SCRIPT],
            cwd=tmp_path,
            env=env,
            timeout_s=1.5,
        )
    parent_pid, grandchild_pid = (
        int(x) for x in pidfile.read_text(encoding="utf-8").split()
    )
    assert _wait_dead(parent_pid), "父包装器应随组收割退出"
    assert _wait_dead(grandchild_pid), "孙后代必须被组收割（旧实现残留为孤儿）"


def test_normal_exit_completes_without_signal(tmp_path: Path) -> None:
    """正常退出零信号：CompletedProcess 原样返回。"""
    done = tmp_path / "done.txt"
    env = {**os.environ, "DONEFILE": str(done)}
    completed = gate._run_owned_group(
        [sys.executable, "-c", "import os; open(os.environ['DONEFILE'],'w').write('ok')"],
        cwd=tmp_path,
        env=env,
        timeout_s=10,
    )
    assert completed.returncode == 0
    assert done.read_text(encoding="utf-8") == "ok"


def test_no_collateral_kill_of_other_process_groups(tmp_path: Path) -> None:
    """无误杀：并行其他进程组（不受守护的旁观进程）不受收割影响。"""
    bystander = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(20)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        pidfile = tmp_path / "pids.txt"
        env = {**os.environ, "PIDFILE": str(pidfile)}
        with pytest.raises(subprocess.TimeoutExpired):
            gate._run_owned_group(
                [sys.executable, "-c", _GRANDCHILD_SCRIPT],
                cwd=tmp_path,
                env=env,
                timeout_s=1.5,
            )
        assert _wait_dead(int(pidfile.read_text(encoding="utf-8").split()[1]))
        time.sleep(0.3)
        assert _alive(bystander.pid), "旁观进程组不得被误杀"
    finally:
        bystander.terminate()
        bystander.wait(timeout=5)


def test_cancel_exception_still_reaps_group(tmp_path: Path) -> None:
    """取消/异常路径：KeyboardInterrupt 上抛前先收割自己的全部后代。"""
    pidfile = tmp_path / "pids.txt"
    env = {**os.environ, "PIDFILE": str(pidfile)}
    real_communicate = subprocess.Popen.communicate

    def interrupted(self, *a, **k):
        time.sleep(0.8)  # 给真实子进程时间完成 spawn+写 pidfile，再模拟取消
        raise KeyboardInterrupt

    subprocess.Popen.communicate = interrupted  # type: ignore[method-assign]
    try:
        with pytest.raises(KeyboardInterrupt):
            gate._run_owned_group(
                [sys.executable, "-c", _GRANDCHILD_SCRIPT],
                cwd=tmp_path,
                env=env,
                timeout_s=10,
            )
    finally:
        subprocess.Popen.communicate = real_communicate  # type: ignore[method-assign]
    parent_pid, grandchild_pid = (
        int(x) for x in pidfile.read_text(encoding="utf-8").split()
    )
    assert _wait_dead(parent_pid)
    assert _wait_dead(grandchild_pid)
