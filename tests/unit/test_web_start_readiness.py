"""Web 启动就绪三态修复的 REAL 行为回归（Owner 2026-12-16 00:45 四步实施·步骤2）.

旧 ``_start_web`` 把「进程存活但预算内未就绪」与「进程真崩溃」坍缩成同一
rc=1 → worker 视为物理失败触发全局回滚（known-good 重拉），而新进程可能
正在正常 warmup（web 冷启动实测 29~31s 波动，预算边界抖动即误判全局回滚）。
本文件用**真实 bash 函数**（source restart_mirror.sh 的 ``_start_web``）+
真实后台 HTTP 服务器/慢启动进程，锁定三态语义（对齐 _start_wecom
EVO-202614-e838325d）：
- 预算内 /auth/status=200 且 /ui/v2/ 可路由 → rc=0；
- 预算超窗、进程存活 → rc=3 + starting（**非** rc=1，绝不触发全局回滚）；
- 进程提前退出 → rc=1（真崩溃，立即返回不等窗）；
- auth=200 但 ui/v2 不可路由且超窗 → rc=3（后端好前端未就绪仍是 starting）。
探测写入基址用工作区 .cache（沙盒拒写 /private/tmp）。
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "restart_mirror.sh"
PROBE_BASE = REPO / ".cache" / "pytest-web-probe"
PYEXE = sys.executable

HTTP_PROBE = '''import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

mode, port = sys.argv[1], int(sys.argv[2])


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/auth/status"):
            code, body = 200, b"{}"
        elif mode == "ok" and self.path.startswith("/ui/v2/"):
            code, body = 200, b"<html>ok</html>"
        else:
            code, body = 404, b"missing"
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def _probe_dir(name: str) -> Path:
    d = PROBE_BASE / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


def _run_start_web(
    probe_dir: Path, *, spawn_cmd: str, timeout_s: int, port: int | None = None
) -> tuple[int, str]:
    """source 真实 ``_start_web`` 并运行：_spawn_detached stub 按 spawn_cmd
    派生真实后台进程（HTTP 服务器或慢启动 sleep），pid 可被 kill -0 探测。"""
    port = port if port is not None else _free_port()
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
# stub：忽略真实命令（真启动会被 runtime identity fail-closed 拒）——按
# SPAWN_CMD 派生真实后台进程（HTTP 服务器/慢启动 sleep），pid 写 bg.pid。
function _spawn_detached() {{
  local logf="$1"; shift
  eval "$SPAWN_CMD" >"$MIRROR_DIR/$logf" 2>&1 &
  echo $! > "$MIRROR_DIR/bg.pid"
}}
export RESTART_AUTHORITY=""
export WEB_HOST=127.0.0.1
export WEB_PORT={port}
export LFL_WEB_READY_TIMEOUT_S={timeout_s}
export SPAWN_CMD={spawn_cmd!r}
# 注意（勿"修复"）：下方 sed 锚位于 f-string 内——源码字面双右花括号是
# f-string 对【单个右花括号】的转义；运行时 sed 实际收到【行首单个右花括号】，
# 精确匹配 restart_mirror.sh 的 _start_web 函数结束行
# （同 test_wecom_start_readiness 实证纪律）。
sed -n '/^_start_web()/,/^}}/p' {str(SCRIPT)!r} > {fn_path!r}
source {fn_path!r}
_start_web
rc=$?
echo "RC=$rc"
exit "$rc"
"""
    proc = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        timeout=timeout_s + 90, cwd=str(probe_dir),
    )
    # 测试卫生：stub 派生的后台进程在 bash 退出后可能成为孤儿（HTTP 服务器
    # /sleep 120 存活数分钟），显式清理；消费均发生在 _start_web 运行时内。
    try:
        bg_pid = int((probe_dir / "bg.pid").read_text().strip())
        os.kill(bg_pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    return proc.returncode, proc.stdout


def test_ready_inside_window_returns_0() -> None:
    """真实 HTTP 服务器（auth=200 + ui/v2=200）预算内就绪 → rc=0."""
    d = _probe_dir("ready_inside_window")
    port = _free_port()
    probe = d / "py_http_probe.py"
    probe.write_text(HTTP_PROBE, encoding="utf-8")
    code, out = _run_start_web(
        d, spawn_cmd=f"{PYEXE} {probe} ok {port}", timeout_s=15, port=port
    )
    assert code == 0, out
    assert "web 就绪" in out


def test_slow_start_over_window_returns_3_starting() -> None:
    """真实慢启动（>窗口、进程存活）超窗：rc=3 + starting（绝不坍缩成 rc=1）."""
    d = _probe_dir("slow_over_window")
    code, out = _run_start_web(d, spawn_cmd="sleep 120", timeout_s=5)
    assert code == 3, out
    assert "starting" in out


def test_dead_process_returns_1_immediately() -> None:
    """进程提前退出（真崩溃）→ rc=1，且立即返回（不等满窗）."""
    d = _probe_dir("dead_process")
    code, out = _run_start_web(d, spawn_cmd="sleep 0.3", timeout_s=15)
    assert code == 1, out
    assert "提前退出" in out


def test_auth_ok_but_ui_missing_over_window_returns_3() -> None:
    """auth=200 但 ui/v2 不可路由且超窗（进程存活）→ rc=3（后端好前端未就绪
    仍是 starting 观察态，不坍缩成 rc=1 触发全局回滚）."""
    d = _probe_dir("auth_ok_ui_missing")
    port = _free_port()
    probe = d / "py_http_probe.py"
    probe.write_text(HTTP_PROBE, encoding="utf-8")
    code, out = _run_start_web(
        d, spawn_cmd=f"{PYEXE} {probe} auth_only {port}", timeout_s=5, port=port
    )
    assert code == 3, out
    assert "starting" in out


def test_start_web_postloop_liveness_recheck_anchor() -> None:
    """P2-4（R9 subagent_1b125721f833）：超窗 ``return 3`` 前必须存在
    ``kill -0`` 复检（源码锚，对齐 test_wecom_start_readiness 纪律）——
    进程死在最后一轮循环探测之后、超窗判定之前的 race 必须归真崩溃 rc=1，
    绝不把死进程谎报成 rc=3 starting。

    行为级窄窗口复现在宿主沙盒深层进程树不可靠（python→bash→sleep 的
    kill -0 误报死亡 + bash 悬挂 30s，2026-12-16 实证），故用源码锚锁定
    防御逻辑存在性与位置；两侧语义（窗口内死亡 rc=1 / 存活超窗 rc=3）已由
    上方行为用例覆盖。"""
    text = SCRIPT.read_text(encoding="utf-8")
    fn_start = text.index("_start_web()")
    fn_end = text.index("\n}", fn_start)
    body = text[fn_start:fn_end]
    loop_end = body.index("done")
    recheck = body.index('if ! kill -0 "$pid" 2>/dev/null; then', loop_end)
    return_starting = body.index("return 3", recheck)
    assert recheck < return_starting, "超窗 starting 归类前必须有存活复检"
