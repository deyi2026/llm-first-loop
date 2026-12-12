"""check_static_diagnostics 分析器进程组收割的正反例（Owner 22:34 P0）.

RED 实证（2026-12-12，宿主核）：原 subprocess.run(timeout=900) 超时只杀 python
包装器，pyright 的 node 孙进程变 PPID1 孤儿（3×~300% CPU/7.4GiB RSS）并打爆后续
run 的墙钟。本文件用真实 Python→Node 进程链复现该形态并锁定修复语义：
超时/取消路径精确收割全部后代且等待回收（无残留），正常退出不受影响，
同机无关进程（其他 job）绝不被误杀。
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from scripts.check_static_diagnostics import _run_analyzer_in_own_group

_PROBE_TITLE = "lfl-pgroup-probe"


def _node_available() -> bool:
    import shutil

    return shutil.which("node") is not None


def _helper_argv_spawn_grandchild() -> list[str]:
    """helper 的直接子命令：python 包装器再 spawn node 孙（真实 pyright 形态）.

    python 包装器命令行含探针标题（pgrep -f 会匹配它），但收割后父与孙都退出 →
    pgrep 清零；残留非零即孤儿形态（修复失效）。
    """
    node_code = f'process.title="{_PROBE_TITLE}"; setInterval(()=>{{}}, 1000)'
    inner = (
        "import subprocess, time;"
        f"subprocess.Popen(['node', '-e', {node_code!r}]);"
        "time.sleep(300)"
    )
    return ["python3", "-c", inner]


def _probe_pids() -> list[int]:
    # 不经 subprocess.run/communicate（cancel 用例类级 patch Popen.communicate 会
    # 劫持探针自身）——裸 Popen + stdout.read() 绕开被劫持路径。
    try:
        p = subprocess.Popen(
            ["pgrep", "-f", _PROBE_TITLE],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        out = p.stdout.read() if p.stdout else ""
        p.wait(timeout=10)
        return [int(x) for x in out.split() if x.strip().isdigit()]
    except (OSError, ValueError):
        return []


def test_timeout_harvests_grandchild_no_orphan(tmp_path: Path) -> None:
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    # RED 形态：helper 子树里 python 父 sleep 300s 并派生 node 孙 → 2s 超时收割后
    # 父与孙都必须消失（旧实现只杀 python 父，node 变 PPID1 孤儿）。
    with pytest.raises(subprocess.TimeoutExpired):
        _run_analyzer_in_own_group(
            _helper_argv_spawn_grandchild(),
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=2,
        )
    deadline = time.monotonic() + 15
    while _probe_pids() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _probe_pids(), "node 孙进程残留 = 孤儿（修复失效）"


def test_normal_exit_returns_and_kills_nothing(tmp_path: Path) -> None:
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    bystander = subprocess.Popen(
        ["node", "-e", f'process.title="{_PROBE_TITLE}"; setInterval(()=>{{}}, 1000)'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code, out, err = _run_analyzer_in_own_group(
            ["python3", "-c", "print('ok')"],
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=30,
        )
        assert code == 0 and "ok" in out
        alive_after = _probe_pids()
        assert bystander.pid in alive_after  # 无误杀：旁观者（其他 job 模拟）不受影响
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(bystander.pid, signal.SIGKILL)


def test_cancel_path_harvests_and_propagates(tmp_path: Path, monkeypatch) -> None:
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    import scripts.check_static_diagnostics as csd

    # 模拟取消：Popen.communicate 在派发后立刻抛 BaseException——helper 的
    # BaseException 分支必须收割整个子树（python 父 + node 孙）并让异常传播。
    # 用自定义异常而非真 KeyboardInterrupt：K I 会污染 pytest 宿主进程（110 行
    # 实证），自定义类走完全相同的 except BaseException 分支且无害。
    class _FakeRunCancelled(BaseException):
        pass

    def _raise_run_cancelled(self, input=None, timeout=None):  # noqa: ANN001
        raise _FakeRunCancelled

    monkeypatch.setattr(subprocess.Popen, "communicate", _raise_run_cancelled)
    with pytest.raises(_FakeRunCancelled):
        csd._run_analyzer_in_own_group(
            _helper_argv_spawn_grandchild(),
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=30,
        )
    deadline = time.monotonic() + 15
    while _probe_pids() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _probe_pids(), "取消路径残留 node 孙 = 孤儿"
