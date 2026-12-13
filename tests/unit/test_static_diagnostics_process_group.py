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

# R9 patch 179a6631707c P2-5：探针 title 绑定当前 pytest worker 进程 PID——
# xdist 多 worker 并发时各 worker 的 node 孙互不交叉匹配（否则一个用例的存活
# node 会被另一 worker 的「零残留」断言误判为孤儿 → flaky）。
_PROBE_TITLE = f"lfl-pgroup-probe-{os.getpid()}"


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


_NODE_CODE_LITERAL = f'process.title="{_PROBE_TITLE}"; setInterval(()=>{{}}, 1000)'


def test_parent_sigterm_harvests_analyzer_group_no_orphan(
    tmp_path: Path,
) -> None:
    """Owner 01:47 缺口①②（RED/GREEN）：父进程被 SIGTERM 时必须先收割分析器组.

    真实三进程链：pytest → 「父」子进程（装 helper 的临时 SIGTERM handler 并运行
    分析器）→ python 包装器 → node 孙。外部 2s 后对父发 SIGTERM——默认 SIGTERM
    不跑 except（旧实现 node 孙孤儿化）；修复后 handler 先收割本组再按默认行为
    自我终止。断言：父以 SIGTERM 终止（returncode=-15）且父/孙零残留。
    """
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    repo_root = Path(__file__).resolve().parents[2]
    runner = tmp_path / "parent_sigterm_runner.py"
    inner = (
        "import subprocess, time; "
        f"subprocess.Popen(['node', '-e', {_NODE_CODE_LITERAL!r}]); "
        "time.sleep(300)"
    )
    runner.write_text(
        "\n".join(
            [
                "import os, signal, sys, threading, time",
                f"sys.path.insert(0, {str(repo_root)!r})",
                "import scripts.check_static_diagnostics as csd",
                f"argv = ['python3', '-c', {inner!r}]",
                "def shoot():",
                "    time.sleep(2)",
                "    os.kill(os.getpid(), signal.SIGTERM)",
                "threading.Thread(target=shoot, daemon=True).start()",
                "csd._run_analyzer_in_own_group(",
                f"    argv, cwd={str(tmp_path)!r}, env=dict(os.environ), timeout_s=60,",
                ")",
                "print('NOT-REACHED')",
            ]
        ),
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        ["python3", str(runner)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        code = proc.wait(timeout=60)
        assert code == -15, f"父应按默认 SIGTERM 终止，实得 {code}"
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            proc.kill()
    deadline = time.monotonic() + 15
    while _probe_pids() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _probe_pids(), "父 SIGTERM 后分析器组残留 = 孤儿（缺口①未闭合）"


def test_leader_exit_defensive_harvest_residual_descendant(
    tmp_path: Path,
) -> None:
    """Owner 01:47 缺口③（RED/GREEN）：leader 正常退出但后代残留 → 正常路径防御收割.

    分析器命令：python leader spawn 后台 node 孙后立即退出——旧实现 communicate
    正常返回即认为结束（node 孙孤儿存活）；修复后正常路径探测组残留并收割。
    """
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    inner = (
        "import subprocess; "
        f"subprocess.Popen(['node', '-e', {_NODE_CODE_LITERAL!r}], "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "print('ok')"
    )
    code, out, err = _run_analyzer_in_own_group(
        ["python3", "-c", inner],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_s=30,
    )
    assert code == 0 and "ok" in out
    deadline = time.monotonic() + 15
    while _probe_pids() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _probe_pids(), "leader 已退出但 node 孙残留 = 孤儿（缺口③未闭合）"


def test_parent_sighup_harvests_analyzer_group_no_orphan(
    tmp_path: Path,
) -> None:
    """R9 增量审查 1e3cecc5825d F1 回归：父被 SIGHUP（tmux/SSH 挂断）也必须收割.

    与 test_parent_sigterm_* 同构，信号换 SIGHUP——修复前 SIGHUP 默认终止父进程
    且不跑 handler/except（分析器脱离前台组收不到挂断传播）→ node 孙孤儿。
    """
    if not _node_available():
        pytest.skip("node 不可用：本用例验证真实 Python→Node 链")
    repo_root = Path(__file__).resolve().parents[2]
    runner = tmp_path / "parent_sighup_runner.py"
    inner = (
        "import subprocess, time; "
        f"subprocess.Popen(['node', '-e', {_NODE_CODE_LITERAL!r}], "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "time.sleep(300)"
    )
    runner.write_text(
        "\n".join(
            [
                "import os, signal, sys, threading, time",
                f"sys.path.insert(0, {str(repo_root)!r})",
                "import scripts.check_static_diagnostics as csd",
                f"argv = ['python3', '-c', {inner!r}]",
                "def shoot():",
                "    time.sleep(2)",
                "    os.kill(os.getpid(), signal.SIGHUP)",
                "threading.Thread(target=shoot, daemon=True).start()",
                "csd._run_analyzer_in_own_group(",
                f"    argv, cwd={str(tmp_path)!r}, env=dict(os.environ), timeout_s=60,",
                ")",
                "print('NOT-REACHED')",
            ]
        ),
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        ["python3", str(runner)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        code = proc.wait(timeout=60)
        assert code == -1, f"父应按默认 SIGHUP 终止，实得 {code}"
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            proc.kill()
    deadline = time.monotonic() + 15
    while _probe_pids() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _probe_pids(), "父 SIGHUP 后分析器组残留 = 孤儿（F1 未闭合）"
