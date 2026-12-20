#!/usr/bin/env bash
# ci_gate.sh — R9 CI 同款三件套门禁（一条命令本地复现）
#
# 链路: ruff → 测试环境声明门禁 → pyright → WebUI → 全量门禁（并行集 + 串行补集）
#
# ⚠️ 门禁不降级（R9-WF-01c 常驻原则）: tier0 仅是开发回路预检（分钟级反馈），
#    提交门禁恒为【全量】——本脚本最后一步永远跑全量用例，任何"分层=可以少跑"
#    的解读都被本脚本的结构否定。
#
# 依赖: uv sync --frozen --extra dev（R9-IMM-03 一键安装三件套）
#
# 用法:
#   bash scripts/ci_gate.sh            # 全链路（全量覆盖，不重复 tier0）
#   bash scripts/ci_gate.sh --release  # 共通门禁 + 必须完成类型分析 + 不接受复跑放行
#   bash scripts/ci_gate.sh --quick    # 仅预检（tier0，开发回路；不构成提交门禁）
#
# GitHub only: --ci-serial and three --ci-parallel-N parts together cover
# the gate. No individual part is an R9 result. Local/release never shard.
# Phase 2 接线占位（本批不实现）:
#   - 守卫 WARN 汇总: pytest tests/unit/test_arch_guards.py -m guard-report
#     （test_arch_guards.py 属 R9 Phase 2 守卫重建产物，本批未收编；接线时追加在
#      全量步骤之后、作为 WARN 汇总呈现，不阻断 CI）

set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd -P)"
# Git hooks and nested tools can export repository-local variables. In particular,
# GIT_COMMON_DIR can redirect even `git init --bare <fixture>` into the live
# repository's config. CI owns its checkout; child tests must discover their own.
_git_local_vars="$(git rev-parse --local-env-vars)"
for _git_var in $_git_local_vars GIT_NAMESPACE GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM; do
  unset "$_git_var"
done
if [[ "$(git config --local --bool --get core.bare 2>/dev/null || true)" == true ]]; then
  echo "[GIT_WORKSPACE_ENVIRONMENT_ERROR] shared core.bare=true; preserve config and investigate its writer before retrying" >&2
  exit 78
fi

# 并行底座自足化（R9-B3 前置/用户原则：阻碍并行执行的环境陷阱要修）：
# 1) PY 解析——worktree 自带 .venv 优先；无则回落主检出区 .venv（worktree 共享 venv 可用，
#    但必须配 PYTHONPATH 指向本 worktree src，否则 editable 安装锚定旧主区 src → 静默测错代码树）
# 2) PYTHONPATH 前置本树 src——任何 worktree/旧主区运行 ci_gate，被测代码恒为本树。
PY="${PY:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  MAIN_WT="$(git worktree list --porcelain | sed -n '1s/^worktree //p')"
  [[ -x "$MAIN_WT/.venv/bin/python" ]] && PY="$MAIN_WT/.venv/bin/python"
fi
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
MODE="${1:-full}"
case "$MODE" in
  full|--quick|--release|--ci-serial|--ci-parallel-[012]) ;;
  *) echo "Usage: bash scripts/ci_gate.sh [full|--quick|--release|--ci-serial|--ci-parallel-{0,1,2}]" >&2; exit 2 ;;
esac

# Python fixtures must not inherit a temp directory inside any checkout.
# Node gets its own isolated temp below; keep valid external caller temps.
# Drop only polluted inherited variables, without touching their contents.
CI_GIT_COMMON="$(git rev-parse --git-common-dir 2>/dev/null || true)"
CI_REPO_ROOT="$ROOT"
if [[ -n "$CI_GIT_COMMON" ]]; then
  CI_REPO_ROOT="$(cd "$CI_GIT_COMMON/.." 2>/dev/null && pwd -P)" || CI_REPO_ROOT="$ROOT"
fi
for CI_TMP_VAR in TMPDIR TMP TEMP; do
  CI_TMP_VALUE="${!CI_TMP_VAR:-}"
  [[ -n "$CI_TMP_VALUE" ]] || continue
  CI_TMP_REAL="$(cd "$CI_TMP_VALUE" 2>/dev/null && pwd -P)" || continue
  if [[ "$CI_TMP_REAL" == "$ROOT" || "$CI_TMP_REAL" == "$ROOT/"* ||
        "$CI_TMP_REAL" == "$CI_REPO_ROOT" || "$CI_TMP_REAL" == "$CI_REPO_ROOT/"* ]]; then
    unset "$CI_TMP_VAR"
    echo "[R9_ENV] ignored checkout-local $CI_TMP_VAR; Python uses external temp"
  fi
done

# Fail before long analysis when a clean environment lacks test-only dependencies.
if ! "$PY" -c 'import jsonschema, pytest, xdist'; then
  echo "❌ CI test dependencies unavailable; run uv sync --locked --extra dev" >&2
  exit 1
fi

# Match uv run for child commands such as ExecuteCommandTool's pytest --version.
# Keep the selected interpreter's environment, including the worktree fallback.
PY_BIN="$(cd "$(dirname "$(command -v "$PY")")" && pwd -P)"
export PATH="$PY_BIN:$PATH"

# Two cooperating gates may progress on one repository. Timing-sensitive
# phases are exclusive. Only dedicated holders open the lock files; test
# descendants cannot inherit them, and holders exit if the gate dies.
CI_RESOURCE_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
if [ -z "$CI_RESOURCE_DIR" ]; then CI_RESOURCE_DIR="$ROOT/data/.ci-test-home"; fi
mkdir -p "$CI_RESOURCE_DIR"
CI_LOCK_PID=""
CI_LOCK_ACK=""
CI_SLOT_PID=""
CI_PHASE_PID=""
ci_release_holder() {
  if [ -n "$1" ]; then kill "$1" 2>/dev/null || true; wait "$1" 2>/dev/null || true; fi
}
ci_release_resources() {
  ci_release_holder "$CI_LOCK_PID"
  ci_release_holder "$CI_PHASE_PID"
  ci_release_holder "$CI_SLOT_PID"
  if [ -n "$CI_LOCK_ACK" ]; then rm -f "$CI_LOCK_ACK"; fi
}
trap ci_release_resources EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
ci_acquire_holder() {
  local mode="$1"
  shift
  CI_LOCK_ACK="$(mktemp /tmp/r9-resource.XXXXXX)"
  python3 -u - "$$" "$mode" "$@" > "$CI_LOCK_ACK" 2>&1 <<'CI_LOCK_PY' &
import fcntl, os, stat, sys, time
parent, mode = int(sys.argv[1]), sys.argv[2]

def open_lock(path):
    # flock on local POSIX filesystems needs no write access to an existing
    # inode. Keep the same shared Git-common-dir locks across worktrees.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            # Fresh checkouts may create their own locks with the existing
            # umask. Read-only linked trees need Host-provisioned shared locks.
            # Never fall back to a per-worktree lock or widen the sandbox.
            try:
                fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o666)
            except FileExistsError:
                fd = os.open(path, flags)
    except (PermissionError, FileNotFoundError):
        sys.exit("R9 shared lock unavailable; Host must provision readable lock: " + path)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("R9 shared lock is not a single-link regular file: " + path)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise

files = [open_lock(path) for path in sys.argv[3:]]
lock = fcntl.LOCK_SH if mode == "shared" else fcntl.LOCK_EX
deadline = time.monotonic() + 3600
while os.getppid() == parent:
    for file in files:
        try:
            fcntl.flock(file.fileno(), lock | fcntl.LOCK_NB)
        except BlockingIOError:
            continue
        print("ACQUIRED", flush=True)
        while os.getppid() == parent:
            time.sleep(0.2)
        sys.exit(0)
    if time.monotonic() >= deadline:
        sys.exit("CI gate resource timeout")
    time.sleep(0.25)
CI_LOCK_PY
  CI_LOCK_PID=$!
  while kill -0 "$CI_LOCK_PID" 2>/dev/null; do
    if grep -q '^ACQUIRED$' "$CI_LOCK_ACK"; then
      rm -f "$CI_LOCK_ACK"
      CI_LOCK_ACK=""
      return 0
    fi
    sleep 0.2
  done
  cat "$CI_LOCK_ACK" >&2
  return 1
}
ci_acquire_holder exclusive "$CI_RESOURCE_DIR/r9-gate-slot-1.lock" "$CI_RESOURCE_DIR/r9-gate-slot-2.lock"
CI_SLOT_PID="$CI_LOCK_PID"
CI_LOCK_PID=""
ci_resource_phase() {
  ci_release_holder "$CI_PHASE_PID"
  CI_PHASE_PID=""
  echo "[R9_RESOURCE] waiting for $1 phase"
  ci_acquire_holder "$1" "$CI_RESOURCE_DIR/r9-gate-resource.lock"
  CI_PHASE_PID="$CI_LOCK_PID"
  CI_LOCK_PID=""
  echo "[R9_RESOURCE] acquired $1 phase"
}
ci_resource_phase shared

echo "═══ [1/5] Ruff 全树静态诊断门禁（精确历史债 ratchet；修改文件零红）═══"
if [[ "$MODE" != --ci-parallel-* ]]; then
# 2026-10-08 CI contract: immutable gen201 baseline, every full-tree error visible.
# Fail on any new fingerprint/additional occurrence; all modified Python files
# must be 0-error even if the error predates this commit. A ledger edit itself
# is blocked unless independently reviewed under new governance. Never use
# arbitrary LFL_R9_BASE to reclassify already-known historical source debt.
"$PY" scripts/check_static_diagnostics.py --tool ruff

echo "═══ [2/5] 测试环境声明门禁（精确压缩预算断言必须声明 COMPACT_RATIO）═══"
# R817 教训固化（2026-09-09）：压缩阈值 = max_chars × COMPACT_RATIO（env 直读，
# history_budget_prep.py）。携带精确数值断言的测试若不声明环境依赖，
# ambient/.env 残留（load_env_file 写缺失键）可令其在零代码改动下翻红/漂移。
# 静态全树扫描，违例即阻断；规则与修复样例见 scripts/check_test_env_pins.py。
"$PY" scripts/check_test_env_pins.py

echo "═══ [3/5] Pyright 全树静态诊断门禁（精确历史债 ratchet；修改文件零红）═══"
# D6 收尾（2026-10-22）：墙钟超限时该步以 advisory 放行（exit 0），本轮没有类型
# 诊断数据，脚本落机器可读态 status=unknown（scripts/check_static_diagnostics.py）。
# 放行语义保持不变——环境性超时不该把开发侧 push 门禁变成永久红；但结论行不得
# 再声称「pyright 已通过」。此处捕获该状态，末行按实际状态二分呈现。
set +e
if [[ "$MODE" == "--release" ]]; then
  PYRIGHT_OUT="$("$PY" scripts/check_static_diagnostics.py --tool pyright --require-complete 2>&1)"
else
  PYRIGHT_OUT="$("$PY" scripts/check_static_diagnostics.py --tool pyright 2>&1)"
fi
PYRIGHT_RC=$?
set -e
printf '%s\n' "$PYRIGHT_OUT"
[[ "$PYRIGHT_RC" -eq 0 ]] || exit "$PYRIGHT_RC"
if [[ "$PYRIGHT_OUT" == *"status=unknown"* ]]; then
  PYRIGHT_STATUS=unknown
  if [[ "$MODE" == "--release" ]]; then
    echo "❌ Release requires completed type analysis; pyright=UNKNOWN" >&2
    exit 3
  fi
else
  PYRIGHT_STATUS=complete
fi

# ═══ Gen498（GOAL-20261210-e45cd68b Fix1b）：测试面诚实性扫描（恒真断言）═══
# 独审材料投影测试面后，本扫描提供机械层兜底（全仓测试文件）；R9 全量真实运行
# 是运行层兜底；full_test test-surface 诚实性审查是语义层兜底。三层任一失守都 fail。
echo "═══ [3.5/5] 测试面诚实性扫描（恒真断言检测）═══"
"$PY" scripts/check_test_honesty.py
fi

echo "═══ [4/5] 测试运行前置：隔离 HOME + 从候选源码构建 WebUI ═══"
# The MCP sandbox HOME is under /var/...; CatastrophicGuard intentionally
# blocks rm -rf /var/... even when the test calls that path "$HOME/data".
# Give pytest its own private, workspace-local, ignored HOME rather than
# weakening any safety assertion. The R9 PROBE worktree is removed by the
# wrapper; neither production HOME nor production data is touched.
CI_TEST_HOME="$ROOT/data/.ci-test-home"
CI_TEST_TMP="$CI_TEST_HOME/tmp"
CI_TEST_VITE_CACHE="$CI_TEST_HOME/vite-cache"
mkdir -p "$CI_TEST_TMP" "$CI_TEST_VITE_CACHE"
chmod 700 "$CI_TEST_HOME" "$CI_TEST_TMP" "$CI_TEST_VITE_CACHE"
export HOME="$CI_TEST_HOME"
# Scope workspace-local temp files to Node commands below. Python fixtures
# need the system temp directory: placing them under this Git checkout makes
# otherwise non-repository workspaces inherit this repository via Git discovery.
export LFL_CI_VITE_CACHE_DIR="$CI_TEST_VITE_CACHE"

# Playwright resolves its browser binary below HOME by default; since pytest
# has a deliberately isolated HOME, point it at the preinstalled *binary*
# cache for this OS account. Browser profiles still use pytest tmp_path.
# This is read-only reuse of installed test dependencies, not the user's
# live Chrome profile, and does not download anything from the network.
if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" ]]; then
  ACCOUNT_HOME="$("$PY" -c 'import os, pwd; print(pwd.getpwuid(os.getuid()).pw_dir)')"
  for BROWSER_CACHE in "$ACCOUNT_HOME/Library/Caches/ms-playwright" "$ACCOUNT_HOME/.cache/ms-playwright"; do
    if [[ -d "$BROWSER_CACHE" ]]; then
      export PLAYWRIGHT_BROWSERS_PATH="$BROWSER_CACHE"
      break
    fi
  done
fi

# Git intentionally does not track webui/dist or webui/node_modules. The
# isolated R9 PROBE must BUILD assets from its own candidate sources:
# otherwise tests expecting /ui/v2/ fail with 404, unrelated to source.
# Reuse only installed dependency binaries from the canonical main worktree,
# not its dist (which could be stale or from a different commit). Never
# fetch dependencies from the network at a release qualification gate.
if [[ ! -d "$ROOT/webui/node_modules" ]]; then
  MAIN_WT="$(git worktree list --porcelain | sed -n '1s/^worktree //p')"
  if [[ ! -d "$MAIN_WT/webui/node_modules" ]]; then
    echo "❌ CI WebUI dependencies unavailable; preinstall pinned dependencies offline before gate" >&2
    exit 1
  fi
  ln -s "$MAIN_WT/webui/node_modules" "$ROOT/webui/node_modules"
fi
if ! (cd "$ROOT/webui" && TMPDIR="$CI_TEST_TMP/" TMP="$CI_TEST_TMP" TEMP="$CI_TEST_TMP" npm run build) >/dev/null; then
  echo "❌ CI WebUI candidate build failed" >&2
  exit 1
fi
test -f "$ROOT/webui/dist/index.html" || { echo "❌ CI WebUI candidate dist missing" >&2; exit 1; }

# Each hosted worker builds the actual candidate Web assets. Run Vitest,
# static checks and the timing-sensitive complements once on a separate VM.
# A failing shard stays red. GitHub can retry that job without rerunning peers.
if [[ "$MODE" == --ci-parallel-* ]]; then
  export PYTEST_XDIST_AUTO_NUM_WORKERS=4
  echo "Python CI subset ${MODE##*-} (not a standalone R9 result)"
  shard_tmp="$(mktemp -d /tmp/ci_shard.XXXXXX)"
  report="$shard_tmp/report.xml"
  rc=0
  "$PY" -m pytest -p scripts.ci_shard --ci-shard="${MODE##*-}" \
    --dist worksteal -n auto -q --durations=15 \
    -m "not real_llm and not serial_signal and not serial_perf" --junitxml="$report" || rc=$?
  echo "CI shard JUnit: $report"
  case "$rc" in
    0) "$PY" eval/rules/red_reconciliation.py --report "$report" ;;
    1) "$PY" eval/rules/red_reconciliation.py --report "$report" --require-red ;;
  esac
  # Even a registered failure cannot turn a failed shard into success.
  exit "$rc"
fi

echo "═══ WebUI Vitest behavior tests ═══"
(cd "$ROOT/webui" && TMPDIR="$CI_TEST_TMP/" TMP="$CI_TEST_TMP" TEMP="$CI_TEST_TMP" npm test -- --maxWorkers=2 --minWorkers=1)

if [[ "$MODE" == "--quick" ]]; then
  echo "═══ [4/5] pytest tier0 预检（分钟级快反馈，非提交门禁）═══"
  "$PY" -m pytest -m "tier0 and not real_llm" -q
  echo "── quick 模式止于预检：不构成提交门禁（R9-WF-01c）──"
  exit 0
fi

if [[ "$MODE" == "--ci-serial" ]]; then
  echo "CI static, WebUI and serial subset (not a standalone R9 result)"
else
  echo "═══ [5/5] pytest 全量门禁（xdist worksteal 并行；提交门禁恒为全量）═══"
fi
# `-n auto` otherwise schedules 18 workers on this macOS host and can
# collide with another session's full-suite run, failing before pytest can
# even produce FAILED/ERROR node IDs. Bound concurrency; do NOT reduce
# collected test cases, turn off xdist, or reinterpret resource failures as
# passing tests. Operators may explicitly override the worker budget.
export PYTEST_XDIST_AUTO_NUM_WORKERS="${PYTEST_XDIST_AUTO_NUM_WORKERS:-4}"
echo "xdist worker budget=${PYTEST_XDIST_AUTO_NUM_WORKERS} (parallel subset only; serial_signal/serial_perf 走下面的串行补跑)"
# 2026-11-09（P0-1 选择集口径统一，用户授权）：此前并行集合只排 real_llm——
# pyproject 的 addopts 是 `-m "not real_llm"`，不含 serial_signal/serial_perf；
# 两类时序敏感用例必须在 xdist 前单独串行执行。这里补齐两半：
#   ① 并行集合显式排除 serial_signal 与 serial_perf（见下方 pytest 命令行）；
#   ② 被排除的用例在此分别串行补跑——只排不跑 = 静默丢失覆盖，故失败即阻断。
# 注意：命令行 -m 覆盖 addopts 的 -m，条件必须写全，否则 real_llm 会被收进来。
# 位置：放在并行全量之前 = 便宜且高信号的补集先跑，红了不必等整轮全量。
ci_resource_phase exclusive
echo "── serial_signal 串行补跑（并行集合的补集；物理信号时序敏感，失败即阻断）──"
# exit 5 = 一条都没收集到：说明 marker 集合与门禁假设已不符（改名/删除/marker 失效），
# 按 RULE-AI-30 fail-closed 处理——不把它当作「没有 serial 用例，所以通过」。
# 本步红不进 known-reds 对账：现行基线为空（任何红都是新增红）；若将来登记 serial_signal
# 存量红，必须同时接入对账，否则并行/串行两条路径口径分裂。
SERIAL_RC=0
"$PY" -m pytest -m "not real_llm and serial_signal" -q || SERIAL_RC=$?
if [[ "$SERIAL_RC" -eq 5 ]]; then
  echo "❌ serial_signal 选择集为空（pytest exit 5）：并行集合排除了它、这里又没跑到，等于静默丢覆盖，按未通过阻断" >&2
  exit 1
fi
[[ "$SERIAL_RC" -eq 0 ]] || exit "$SERIAL_RC"

# Wall-clock performance gates run alone; parallel workers can inflate their
# measured latency without changing the code path. Thresholds remain unchanged.
echo "── serial_perf 串行性能门（隔离 xdist CPU 竞争，阈值不降级）──"
SERIAL_PERF_RC=0
"$PY" -m pytest -m "not real_llm and serial_perf" --ignore=tests/unit/test_state_lifetime_plateau.py -q || SERIAL_PERF_RC=$?
if [[ "$SERIAL_PERF_RC" -eq 5 ]]; then
  echo "❌ serial_perf 选择集为空：性能门未执行，按 fail-closed 阻断" >&2
  exit 1
fi
[[ "$SERIAL_PERF_RC" -eq 0 ]] || exit "$SERIAL_PERF_RC"
# tracemalloc is process-global: use a fresh process, not a long-lived xdist
# worker with unrelated background allocations. Same 10K workload/threshold.
echo "── isolated memory plateau gate (fresh process) ──"
"$PY" -m pytest tests/unit/test_state_lifetime_plateau.py -m "not real_llm and serial_perf" -q

if [[ "$MODE" == "--ci-serial" ]]; then
  # Exactly three serial pytest calls above. Return BEFORE the ordinary
  # xdist command below, which only full/local and release may reach.
  echo "CI serial subset complete; pyright=$PYRIGHT_STATUS"
  exit 0
fi

ci_resource_phase shared

# 2026-10-23（P1 出口判据③ CI 红数对账）：产出 junitxml 供红数对账脚本消费。
# 实测红项与登记基线 eval/rules/known_reds_current.json 对账：超出登记项 = 新红 = 阻断。
# 2026-10-23 修（macOS 可重跑性）：`mktemp <template>.XXXXXX.xml` 在 BSD mktemp 下
# 只会把 "XXXXXX.xml" 当字面量 → 第二次调用即 "File exists" 失败，残留文件让
# 后续每次运行都挂（2026-10-23 14:01 实测：2 个 ci_gate 结论行测试因此变红）。
# 改为"独立临时目录 + 固定文件名"，跨平台且可反复运行。
GATE_TMP="$(mktemp -d /tmp/ci_gate.XXXXXX)"
GATE_XML="$GATE_TMP/report.xml"
GATE_OUT="$GATE_TMP/parallel.log"; GATE_SER="$GATE_TMP/serial.log"
echo "R9 Python gate evidence: $GATE_TMP"
run_logged() {
  local log="$1"; shift
  local statuses
  "$@" 2>&1 | tee "$log"
  statuses=("${PIPESTATUS[@]}")
  if [ "${statuses[1]}" -ne 0 ]; then
    echo "CI gate log writer failed: $log" >&2
    return 125
  fi
  return "${statuses[0]}"
}
if run_logged "$GATE_OUT" "$PY" -m pytest --dist worksteal -n auto -q -m "not real_llm and not serial_signal and not serial_perf" --junitxml="$GATE_XML"; then
  echo "（xdist 全量绿）"
else
  GATE_RC=$?
  # Only pytest exit 1 is eligible for test-level retry.
  if [[ "$GATE_RC" -ne 1 ]]; then
    echo "Parallel test execution incomplete (exit=$GATE_RC); evidence: $GATE_TMP" >&2
    exit "$GATE_RC"
  fi
  # Release cannot accept either flaky or registered reds. Do not spend
  # another full run trying to produce an ineligible result.
  if [[ "$MODE" == "--release" ]]; then
    echo "Release requires a clean parallel result; first-round failure retained: $GATE_TMP" >&2
    exit 1
  fi
  # xdist 假红降级（D-B2-09，第四轮审查采纳）：红 → serial 单点复核——仍红 = 真回归（阻断）。
  # 2026-11-10 加固（判别力缺口，用户授权）：serial 绿**不再**单独构成放行依据。
  # 串行复核把并发负载整个移除，而被移除的负载本身可能就是红的诱因：`--dist loadfile`
  # 下同一文件在单 worker 内串行执行，"只复跑失败文件"同样还原不了全局并发。两种子集
  # 复跑都对「负载相关回归」无判别力。实测反例（同日）：合并树改坏 agent completion 的
  # 超时语义 → 并行红 / 串行绿，被旧判据原样放行。故 serial 绿后必须用**同一并行选择集
  # 再跑一次全量**：仍红 → 并行条件下可复现 → 阻断；转绿 → 才是 D-B2-09 所指的 worker
  # 分布抖动 → 放行并登记观察。
  # 不登记永久 flaky 豁免（假红清单会烂账）。
  # With set -euo pipefail, a zero-match grep would exit the gate before the
  # actual pytest error was surfaced. ERROR fixture/setup nodes matter just
  # as much as FAILED assertions; collect both without masking other failures.
  # 只认 pytest short summary 段，且提取出的路径必须真实存在：产品日志里以
  # "ERROR " 开头的行（例如模块路径 llm_loop.runtime.manifest）不是测试标识，
  # 混进来会让 pytest 收到不存在的路径 → no tests ran → usage error(4)，真实失败
  # 被伪装成门禁脚本错误，D-B2-09 串行复核根本跑不起来。摘要段缺失时 fail_files
  # 为空 → 下方 "No failed test identifiers" 分支 exit 1（fail-closed，不猜）。
  # 单次 grep 同时匹配两类：写成两个 grep 会共用同一 stdin，前一个读到 EOF 后
  # 后一个恒空 → ERROR 摘要行被静默丢弃（准入审查 P1，subagent_1074ccd0465f）。
  fail_files="$({ sed -n '/^=* short test summary info =*$/,$p' "$GATE_OUT" || true; } \
    | { grep -E '^(FAILED|ERROR) ' || true; } \
    | sed -E 's/^(FAILED|ERROR) //' | cut -d: -f1 | sort -u \
    | while IFS= read -r f; do if [ -f "$f" ]; then printf '%s\n' "$f"; fi; done)"
  if [ -z "$fail_files" ]; then
    echo "No failed test identifiers; evidence: $GATE_TMP" >&2
    exit 1
  fi
  n_files="$(echo "$fail_files" | wc -l | tr -d ' ')"
  echo "── xdist 红（${n_files} 文件）→ serial 单点复核（D-B2-09 降级流程）──"
  if run_logged "$GATE_SER" "$PY" -m pytest $fail_files -q -m "not real_llm and not serial_signal and not serial_perf" --junitxml="$GATE_SER.xml"; then  # shellcheck disable=SC2086
    echo "── serial 复核绿 → 并行同构复跑（保持原 xdist 条件；串行绿不构成放行依据）──"
    GATE_RETRY_XML="$GATE_TMP/retry.xml"; GATE_RETRY_OUT="$GATE_TMP/retry.log"
    if run_logged "$GATE_RETRY_OUT" "$PY" -m pytest --dist worksteal -n auto -q -m "not real_llm and not serial_signal and not serial_perf" --junitxml="$GATE_RETRY_XML"; then
      # 2026-11-11（P1-1 暴露面收口）：放行语义不变（抖动不该退化成假红噪声），
      # 但放行必须与「零失败」在**外部输出上可区分**。此前本分支只打印一行 ⚠️ 就继续
      # 往下走，最终仍打无条件 ✅ 结论行——抖动绿与干净绿对下游不可区分，引用「CI 绿」
      # 作发布/合并资格时会把一次真实的首轮红当成零失败证据（RULE-AI-01 完成诚实）。
      GATE_VERDICT="FLAKY-PASS"
      GATE_FLAKY_COUNT="$n_files"
      GATE_FLAKY_MANIFEST="$GATE_TMP/flaky-first-round-files.txt"
      printf '%s\n' "$fail_files" >"$GATE_FLAKY_MANIFEST"
      echo "⚠️ serial 绿 + 并行复跑绿 = xdist 分布抖动（不阻断；结论记为 FLAKY-PASS，首轮红文件清单如下）"
      echo "$fail_files"
      echo "   首轮红清单落盘：$GATE_FLAKY_MANIFEST"
    else
      [ "$?" -ne 125 ] || exit 125
      echo "❌ 并行复跑仍红：串行单跑绿不足以证明改动无害（负载相关回归形态），阻断" >&2
      echo "   首轮红文件清单：" >&2
      echo "$fail_files" >&2
      exit 1
    fi
  else
    SERIAL_RECHECK_RC=$?
    if [[ "$SERIAL_RECHECK_RC" -ne 1 ]]; then
      echo "Serial recheck incomplete (exit=$SERIAL_RECHECK_RC); evidence: $GATE_TMP" >&2
      exit "$SERIAL_RECHECK_RC"
    fi
    # 2026-10-23（P1 出口判据③）：真回归（serial 复现红）→ 先做红数对账。
    #   * 红项全部已登记（存量债）→ 呈现归因后放行（本次提交未引入新红）
    #   * 出现未登记新红 → 阻断（超出登记项）
    # 对账用两轮 junitxml（xdist 下 FAILED 行含随机 worker 前缀，文本解析不可靠）。
    echo "── CI 红数对账（known-reds 登记基线）──"
    # Serial recheck can hide parallel-only regressions. Reconcile both
    # reports and retain all evidence; a failed run must contain red nodes.
    if ! "$PY" eval/rules/red_reconciliation.py --report "$GATE_XML" --require-red ||
       ! "$PY" eval/rules/red_reconciliation.py --report "$GATE_SER.xml" --require-red; then
      echo "❌ 红数对账失败：存在未登记新红或证据不完整（阻断）"
      exit 1
    fi
    GATE_VERDICT="KNOWN-RED"
    echo "⚠️ 红项均为已登记存量红（非零失败；证据：${GATE_TMP}）"
  fi
fi

# guard_report is already collected in the full parallel selection.
# Its advisory diagnostics use pytest warnings; no duplicate collection.

# 结论行：KNOWN-RED / FLAKY-PASS / pyright=UNKNOWN / CLEAN 必须可辨。
# 抖动放行仍是 exit 0，但不得借用「全链路通过」的措辞——那是零失败才配的说法。
if [[ "${GATE_VERDICT:-CLEAN}" == "KNOWN-RED" ]]; then
  echo "⚠️ ci_gate 全链路完成：KNOWN-RED（非零失败，不构成 CLEAN 凭据；证据：${GATE_TMP}）"
  if [[ "$PYRIGHT_STATUS" == "unknown" ]]; then
    echo "   另：pyright=UNKNOWN（本轮无类型诊断数据）"
  fi
elif [[ "${GATE_VERDICT:-CLEAN}" == "FLAKY-PASS" ]]; then
  echo "⚠️ ci_gate 全链路完成：FLAKY-PASS（并行首轮 ${GATE_FLAKY_COUNT} 文件红 → serial 单点复核绿 → 并行同构复跑绿 = xdist 分布抖动放行，非零失败）"
  echo "   本次结果不得引用为「全量零失败」凭据（发布/合并资格以 CLEAN 绿为准）；首轮红清单：${GATE_FLAKY_MANIFEST}"
  if [[ "$PYRIGHT_STATUS" == "unknown" ]]; then
    echo "   另：pyright=UNKNOWN（本轮无类型诊断数据），同样不得引用为类型检查通过。"
  fi
elif [[ "$PYRIGHT_STATUS" == "unknown" ]]; then
  echo "⚠️ ci_gate 全链路完成，但 pyright=UNKNOWN（本轮无类型诊断数据，非 PASS）："
  echo "   ruff + env-pin 声明门禁 + WebUI + 全量门禁（并行集 + 串行补集）均已通过；"
  echo "   发布资格（release.yml 带 --require-complete）不得引用本次结果作为类型检查通过。"
else
  echo "✅ ci_gate 全链路通过（ruff + env-pin 声明门禁 + pyright + WebUI + 全量门禁 = 并行集 + 串行补集）"
fi
