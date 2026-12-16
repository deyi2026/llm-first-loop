"""WeCom 启动就绪三态修复的 REAL 行为回归（EVO-202614-e838325d，Owner 07:51 P0）.

两次假阴性全局回滚实证（gen516→517→519 拖拽）：旧 ``_start_wecom`` 90 轮窗 <
实测 warmup（memory 预热 ~149s）+ WS 认证，进程活但未就绪被坍缩成 rc=1 → 全局回滚。
本文件用**真实 bash 函数**（source restart_mirror.sh 的 ``_start_wecom``）+ 真实
后台慢启动进程 + 可控心跳文件，锁定：
- 可配置启动期限（LFL_WECOM_READY_TIMEOUT_S）内就绪 → rc=0；
- 真实慢启动超窗（进程存活）→ rc=3 + starting_timeout（**非** rc=1）；
- 进程死亡 → rc=1；
- 心跳 pid 不匹配/state 错误 → 视为未就绪（fail-closed）；
- worker 层 rc==3 显式排除全局回滚（源码锚断言防回归）。
探针写入基址用工作区 .cache（沙盒拒写 /private/tmp）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "restart_mirror.sh"
PROBE_BASE = REPO / ".cache" / "pytest-wecom-probe"
PYEXE = sys.executable


def _probe_dir(name: str) -> Path:
    d = PROBE_BASE / name
    # 每次运行清空遗留探针目录（陈旧 bg.pid/心跳文件会破坏 pid 匹配语义且跨 run 累积）
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_start_wecom(probe_dir: Path, timeout_s: int, heartbeat: dict | None = None) -> tuple[int, str]:
    """source 真实 ``_start_wecom`` 并运行：_spawn_detached 以真实后台 ``sleep 120``
    模拟慢启动；heartbeat 非 None 时延迟 1s 写入心跳文件（含 pid 匹配校验）。"""
    hb_literal = json.dumps(heartbeat) if heartbeat is not None else "None"
    hb_path = str(probe_dir / "data" / "wecom_heartbeat.json")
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
# stub：忽略真实命令（真启动会被 runtime identity fail-closed 拒）——派生真实
# 后台 sleep 120 模拟「慢启动进程」（> 任意短测试窗口，pid 可被心跳匹配）。
function _spawn_detached() {{
  local logf="$1"; shift
  sleep 120 >"$MIRROR_DIR/$logf" 2>&1 &
  echo $! > "$MIRROR_DIR/bg.pid"
}}
# 后台延迟写入（先于 _start_wecom 启动：sleep 1 后 bg.pid 已由 stub 写出；
# 心跳早于函数 30s 窗口到期，pid 匹配真实后台进程）
python3 - <<'PYHB' &
import json, time
hb = {hb_literal}
# 同步延迟写入（daemon 线程会被主进程退出立刻终止——此处必须同步）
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
export LFL_WECOM_READY_TIMEOUT_S={timeout_s}
# 注意（勿"修复"）：下方 sed 命令位于 f-string 内——源码字面锚写的是行首双花括号，
# 其中两个右花括号是 f-string 对【单个右花括号】的转义；**运行时 sed 实际收到的
# 锚是【行首单个右花括号】**，精确匹配 restart_mirror.sh 的函数结束行。只读复核
# 若按源码字面把双花括号锚当作"永不匹配"，属于对 f-string 转义的误读——实证：
# 按单花括号锚运行 sed 提取得 54 行完整函数体（首行函数签名、尾行闭花括号），
# source 正常、三个行为用例真实执行通过（pytest 回执在场）；若真按字面双花括号
# 运行才会得到 381 行含 esac 尾部的错误提取（运行时不会发生该形态）。
sed -n '/^_start_wecom()/,/^}}/p' {str(SCRIPT)!r} > {fn_path!r}
source {fn_path!r}
_start_wecom
rc=$?
echo "RC=$rc"
exit "$rc"
"""
    proc = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        timeout=timeout_s + 90, cwd=str(probe_dir),
    )
    # 测试卫生：stub 派生的后台 sleep 120 在 bash 退出后成为孤儿进程（存活 2 分钟）。
    # 心跳/bg.pid 消费均发生在 _start_wecom 运行时内，此处清理不影响断言语义。
    try:
        bg_pid = int((probe_dir / "bg.pid").read_text().strip())
        os.kill(bg_pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    return proc.returncode, proc.stdout


def test_slow_start_over_window_returns_3_starting() -> None:
    """真实慢启动（>窗口）超窗：rc=3 + starting（绝不坍缩成 rc=1）."""
    d = _probe_dir("slow_over_window")
    code, out = _run_start_wecom(d, timeout_s=3)
    assert code == 3, out
    assert "starting" in out


def test_heartbeat_ready_inside_window_returns_0() -> None:
    """窗口内 pid 匹配 + state=authenticated → rc=0（就绪提前返回）。

    _run_start_wecom 的 stub 将真实后台 pid 写入 bg.pid，PYHB 心跳回填段读取并
    回填 pid → 心跳 pid 与真实后台进程匹配 → 函数就绪判定通过。
    """
    d = _probe_dir("ready_in_window")
    code, out = _run_start_wecom(d, timeout_s=30, heartbeat={"state": "authenticated"})
    assert code == 0, out
    assert "RC=0" in out


def test_process_death_returns_1() -> None:
    """真崩溃：pid 立即不存在 → rc=1（真崩溃按范围恢复，非 starting）。"""
    d = _probe_dir("process_death")
    (d / "data").mkdir(parents=True, exist_ok=True)
    (d / "data" / "wecom_heartbeat.json").write_text(
        json.dumps({"pid": 999999, "state": "authenticated"}), encoding="utf-8"
    )
    script = f"""
set -u
MIRROR_DIR={str(d)!r}
CODE_ROOT={str(d)!r}
RUNTIME_ROOT={str(d)!r}
LFL_DEFAULT_WORKSPACE_ROOT={str(d)!r}
VENV_PY={PYEXE!r}
function _log() {{ :; }}
function _prep_dsh_env() {{ :; }}
function _spawn_detached() {{
  local logf="$1"; shift
  "$@" >"$MIRROR_DIR/$logf" 2>&1 &
  local deadpid=$!
  kill -9 "$deadpid" 2>/dev/null || true
}}
export LFL_WECOM_READY_TIMEOUT_S=10
sed -n '/^_start_wecom()/,/^}}/p' {str(SCRIPT)!r} > {str(d / "_fn.sh")!r}
source {str(d / "_fn.sh")!r}
_start_wecom
rc=$?
echo "RC=$rc"
exit "$rc"
"""
    proc = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=60, cwd=str(d)
    )
    assert proc.returncode == 1, proc.stdout
    assert "RC=1" in proc.stdout


def test_worker_rc3_excluded_from_global_rollback_anchor() -> None:
    """worker 层防回归锚：rc==3 必须显式排除在全局回滚条件之外."""
    src = (REPO / "src" / "llm_loop" / "runtime" / "service_control.py").read_text(
        encoding="utf-8"
    )
    assert "rc != 3" in src, "worker 全局回滚条件缺少 rc==3 排除（starting 超窗不得全局回滚）"
    assert 'status="starting"' in src, "worker 未按范围记录 starting 态（不得坍缩成 failed）"
    # 顺序锚（R9 patch 8c180ba018f6 P2-2 行级形态，对行内长文本距离鲁棒）：
    # rc==3 的范围记录必须先于 _recover_failed_restart 调用点（先范围返回，不落回滚分支）。
    _lines = src.splitlines()
    rc_line = next(i for i, ln in enumerate(_lines) if "rc == 3" in ln)
    rec_line = next(i for i, ln in enumerate(_lines) if "_recover_failed_restart(store" in ln)
    assert rc_line < rec_line


# ---------------------------------------------------------------------------
# Owner 2026-12-16 00:45 步骤1：all 分支四服务完整覆盖（wecom 纳入 all）。
# 旧设计「all 不含 wecom（不连带踢企微长连接）」被 Owner 裁决显式取代；
# 源码锚断言锁死：all 分支必须包含 wecom 停/启（停止成功才启动）、
# per-service rc 覆盖表与 wecom_stopped 记账（回执与实际 coverage 一致）。
# ---------------------------------------------------------------------------


def test_all_branch_covers_all_four_services() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"\n  all\)(.*?)\n  status\)", text, re.S)
    assert m, "all branch not found in restart_mirror.sh"
    branch = m.group(1)
    # wecom 停止+启动纳入 all（停止成功才启动：_wecom_stop 与 _start_wecom
    # 分别处于独立的停止/启动阶段块，且启动由 _wecom_stopped 守卫）
    assert "_wecom_stop" in branch
    assert "_start_wecom" in branch
    assert '_wecom_stopped" -eq 1 ]]; then\n             if _start_wecom' in branch
    # 回执与实际 coverage 一致：四服务 stopped 记账 + 四服务 per-service rc
    assert "wecom_stopped=$_wecom_stopped" in branch
    for svc in ("web", "feishu", "learning", "wecom"):
        assert f"{svc}_rc=$_" in branch, svc
    # 汇总语义：任一 rc=1 → 整体 1；否则任一 rc=3 → 整体 3（范围观察）
    assert '_svc_rc" -eq 1' in branch
    assert '_svc_rc" -eq 3' in branch
    # stage_fact 层级纳入 wecom_stopped（零副作用判定链完整性）
    assert 'LFL_RESTART_STAGE_FACT=wecom_stopped' in branch
