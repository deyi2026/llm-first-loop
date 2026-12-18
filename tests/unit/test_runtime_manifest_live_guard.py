"""runtime_manifest 身份活进程守卫（2026-09-24 面板误报实证 → 2026-12-04 收紧）.

原语义：specific 身份只允许被"旧持有者已死 / 就是自己"刷新，探测不可得 fail-open。
2026-12-04 事故（隔离候选实例覆盖生产 identity）证明 fail-open 不可接受：
``ps`` 不可用（沙箱 EPERM）与"旧持有者已死"在原实现里不可区分，守卫等于空转。

现语义（与 authorize_manifest_write 同源）：
  - liveness 主探针 = ``os.kill(pid, 0)``；``ps`` 只判进程族；
  - 存活或**不可判定** → fail-closed 拒写，且 specific 与 merged 两个文件都保护；
  - 旧持有者已死 / pid 复用给非 llm_loop 进程 → 放行（真实重启不被误拦）。

事实来源一律是受控假进程（真实 spawn/kill 的子进程，tag 进 argv）。唯一例外是文末
``test_live_holder_survives_width_limited_ps``：它**模拟**按宽度截断的 ps（Linux
procps 平台差异），该输出不是真实 ps 事实，只用于锁定「守卫必须显式请求宽输出」。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from llm_loop.runtime.manifest import write_manifest


def _spawn(tag: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", tag],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _dead_pid() -> int:
    proc = _spawn("llm_loop.web")
    proc.kill()
    proc.wait(timeout=10)
    return proc.pid


def _ps_available() -> bool:
    try:
        subprocess.run(
            ["ps", "-o", "command=", "-p", str(os.getpid())],
            capture_output=True, text=True, timeout=5, check=True,
        )
    except Exception:
        return False
    return True


def _seed(rt_dir: Path, service: str, pid: int) -> None:
    rt_dir.mkdir(parents=True, exist_ok=True)
    claim = {"service": service, "pid": pid, "identity_ok": True,
             "identity_mode": "enforce"}
    for name in (f"runtime_manifest.{service}.json", "runtime_manifest.json"):
        (rt_dir / name).write_text(json.dumps(claim), encoding="utf-8")


def _writer(service: str) -> dict:
    return {"service": service, "pid": os.getpid(), "identity_ok": True,
            "identity_mode": "enforce"}


def test_live_same_service_pid_not_overwritten(tmp_path: Path) -> None:
    """旧持有者真实存活 → specific 与 merged 身份都不得被覆盖，且不返回落盘路径。"""
    holder = _spawn("llm_loop.web")
    try:
        rt_dir = tmp_path / "runtime"
        _seed(rt_dir, "web", holder.pid)
        before = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}
        out = write_manifest(_writer("web"), tmp_path)
        assert out is None
        after = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}
        assert after == before, "存活持有者的身份文件不得被覆盖"
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_dead_old_pid_allows_overwrite(tmp_path: Path) -> None:
    """旧持有者已死 → 允许正常覆盖（真实重启路径）。"""
    rt_dir = tmp_path / "runtime"
    _seed(rt_dir, "web", _dead_pid())
    out = write_manifest(_writer("web"), tmp_path)
    assert out is not None and out.is_file()
    for name in ("runtime_manifest.web.json", "runtime_manifest.json"):
        assert json.loads((rt_dir / name).read_text())["pid"] == os.getpid()


@pytest.mark.skipif(not _ps_available(), reason="ps 不可用：进程族不可判定，按 fail-closed 处理")
def test_non_llm_loop_old_pid_allows_overwrite(tmp_path: Path) -> None:
    """旧 pid 存活但 argv 非 llm_loop（pid 复用给无关进程）→ 放行。"""
    other = _spawn("cfprefsd-agent")
    try:
        rt_dir = tmp_path / "runtime"
        _seed(rt_dir, "web", other.pid)
        out = write_manifest(_writer("web"), tmp_path)
        assert out is not None and out.is_file()
    finally:
        other.kill()
        other.wait(timeout=10)


def test_ps_failure_fails_closed(tmp_path: Path, monkeypatch) -> None:
    """进程族探测失败 + 旧持有者真实存活 → fail-closed 拒写（原 fail-open 已废止）。"""
    holder = _spawn("llm_loop.web")
    try:
        rt_dir = tmp_path / "runtime"
        _seed(rt_dir, "feishu", holder.pid)
        before = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}

        def _boom(*_a, **_k):
            raise OSError("ps unavailable")

        monkeypatch.setattr(subprocess, "run", _boom)
        assert write_manifest(_writer("feishu"), tmp_path) is None
        after = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}
        assert after == before
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_live_holder_survives_width_limited_ps(tmp_path: Path, monkeypatch) -> None:
    """[应拦实测] 模拟 Linux procps 按宽度截断：存活持有者仍不得被覆盖。

    procps 在未显式给 ``-w``/``-ww`` 时按默认宽度（管道下 80 列）截断 ``command=``；
    受控假进程把 ``llm_loop`` 标记放在 argv 末尾，截断后标记丢失 → 旧实现误判
    ``alive_other`` → 不产生 ``live_holder_conflict`` → fail-open 覆盖存活持有者
    （与 2026-12-04 事故同型）。此处模拟该 ps 行为：仅当守卫显式请求宽输出时返回
    完整命令行；真实进程是否存活仍由 ``os.kill(pid, 0)`` 主探针判定。
    """
    holder = _spawn("llm_loop.web")
    try:
        rt_dir = tmp_path / "runtime"
        _seed(rt_dir, "web", holder.pid)
        before = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}

        full = (
            "/opt/hostedtoolcache/Python/3.13.18/x64/bin/python "
            "-c 'import time; time.sleep(120)' " + "x" * 120 + " llm_loop.web"
        )
        assert "llm_loop" not in full[:80], "用例前提：标记必须落在截断宽度之外"
        real_run = subprocess.run

        def _width_limited_ps(argv, *args, **kwargs):
            if argv and argv[0] == "ps":
                wide = "-ww" in argv or argv.count("-w") >= 2
                return subprocess.CompletedProcess(
                    argv, 0, stdout=(full if wide else full[:80]) + "\n", stderr=""
                )
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", _width_limited_ps)
        out = write_manifest(_writer("web"), tmp_path)
        assert out is None, "宽度受限 ps 下存活持有者仍不得被覆盖（fail-open 回归）"
        after = {p.name: p.read_bytes() for p in rt_dir.glob("runtime_manifest*.json")}
        assert after == before, "存活持有者的身份文件不得被覆盖"
    finally:
        holder.kill()
        holder.wait(timeout=10)
