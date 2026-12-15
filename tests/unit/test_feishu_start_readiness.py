"""Feishu 启动就绪三态修复的 REAL 行为回归（Owner 2026-12-16 00:45 四步实施·步骤2）.

旧 ``_start_feishu`` 两个真实缺陷（对照源码 1044-1082 行实证）：
- 超窗路径（90 轮心跳未见 connected）两个分支都只 ``_log`` 后函数结束——
  bash 隐式返回最后命令（echo）退出码 = **rc=0 假成功**：进程存活但 WS
  未连被回执成启动成功，比 rc=1 坍缩更糟（掩盖事实）；
- 90 轮固定窗不可配置，且窗口语义是迭代计数而非墙钟 deadline。
本文件用**真实 bash 函数**（source restart_mirror.sh 的 ``_start_feishu``）+
真实后台慢启动进程 + 可控心跳文件，锁定三态语义（对齐 _start_wecom
EVO-202614-e838325d）：
- 窗口内心跳 pid 匹配 + state=connected → rc=0；
- 进程提前退出 → rc=1（真崩溃）；
- 超窗、进程存活、心跳未 connected → rc=3 + starting（**非** rc=0 假成功）。
探测写入基址用工作区 .cache（沙盒拒写 /private/tmp）。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "restart_mirror.sh"
PROBE_BASE = REPO / ".cache" / "pytest-feishu-probe"
PYEXE = sys.executable


def _probe_dir(name: str) -> Path:
    d = PROBE_BASE / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_start_feishu(
    probe_dir: Path, *, spawn_cmd: str, timeout_s: int, heartbeat: dict | None = None
) -> tuple[int, str]:
    """source 真实 ``_start_feishu`` 并运行：_spawn_detached stub 按 spawn_cmd
    派生真实后台进程；heartbeat 非 None 时延迟 1s 写入心跳（含 pid 匹配）。"""
    hb_literal = json.dumps(heartbeat) if heartbeat is not None else "None"
    hb_path = str(probe_dir / "data" / "feishu_heartbeat.json")
    fn_path = str(probe_dir / "_fn.sh")
    script = f"""
set -u
MIRROR_DIR={str(probe_dir)!r}
CODE_ROOT={str(probe_dir)!r}
RUNTIME_ROOT={str(probe_dir)!r}
LFL_DEFAULT_WORKSPACE_ROOT={str(probe_dir)!r}
VENV_PY={PYEXE!r}
mkdir -p "$MIRROR_DIR/data"
function _log() {{ echo "[log] $*"; }}
function _prep_dsh_env() {{ :; }}
# stub：忽略真实命令——按 SPAWN_CMD 派生真实后台进程（慢启动 sleep）。
function _spawn_detached() {{
  local logf="$1"; shift
  eval "$SPAWN_CMD" >"$MIRROR_DIR/$logf" 2>&1 &
  echo $! > "$MIRROR_DIR/bg.pid"
}}
# 后台延迟写入（先于 _start_feishu 启动：sleep 1 后 bg.pid 已由 stub 写出；
# 心跳早于窗口到期，pid 匹配真实后台进程）
python3 - <<'PYHB' &
import json, time
hb = {hb_literal}
if hb is not None:
    time.sleep(1)
    realpid = None
    try:
        realpid = int(open({str(probe_dir / "bg.pid")!r}).read().strip())
    except Exception:
        realpid = None
    if realpid is not None:
        hb = dict(hb)
        hb["pid"] = realpid
    with open({hb_path!r}, "w", encoding="utf-8") as f:
        json.dump(hb, f)
PYHB
export LFL_FEISHU_READY_TIMEOUT_S={timeout_s}
export SPAWN_CMD={spawn_cmd!r}
# 注意（勿"修复"）：sed 锚位于 f-string 内——运行时实际收到行首单个右花
# 括号，精确匹配 _start_feishu 函数结束行（同 test_wecom_start_readiness 实证）。
sed -n '/^_start_feishu()/,/^}}/p' {str(SCRIPT)!r} > {fn_path!r}
source {fn_path!r}
_start_feishu
rc=$?
echo "RC=$rc"
exit "$rc"
"""
    proc = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        timeout=timeout_s + 90, cwd=str(probe_dir),
    )
    # 测试卫生：清理 stub 派生的孤儿后台进程。
    try:
        bg_pid = int((probe_dir / "bg.pid").read_text().strip())
        os.kill(bg_pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    return proc.returncode, proc.stdout


def test_heartbeat_connected_inside_window_returns_0() -> None:
    """窗口内 pid 匹配 + state=connected → rc=0（就绪提前返回）."""
    d = _probe_dir("heartbeat_connected")
    code, out = _run_start_feishu(
        d, spawn_cmd="sleep 120", timeout_s=15,
        heartbeat={"state": "connected"},
    )
    assert code == 0, out
    assert "connected" in out


def test_dead_process_returns_1() -> None:
    """进程提前退出（真崩溃）→ rc=1."""
    d = _probe_dir("dead_process")
    code, out = _run_start_feishu(d, spawn_cmd="sleep 0.3", timeout_s=15)
    assert code == 1, out
    assert "退出" in out


def test_alive_over_window_without_heartbeat_returns_3_not_0() -> None:
    """超窗、进程存活、心跳未 connected → rc=3 + starting。

    锁死旧实现假成功 bug：旧代码超窗两个分支只 _log 后函数结束，bash 隐式
    返回 echo 的 rc=0——把「WS 未连」回执成启动成功。修复后必须是 rc=3。
    """
    d = _probe_dir("alive_over_window")
    code, out = _run_start_feishu(d, spawn_cmd="sleep 120", timeout_s=5)
    assert code == 3, out
    assert "starting" in out


def test_mismatched_heartbeat_state_over_window_returns_3() -> None:
    """心跳存在但 state 错误（fail-closed 未就绪）且超窗（进程存活）→ rc=3."""
    d = _probe_dir("mismatched_state")
    code, out = _run_start_feishu(
        d, spawn_cmd="sleep 120", timeout_s=5,
        heartbeat={"state": "processing"},
    )
    assert code == 3, out
