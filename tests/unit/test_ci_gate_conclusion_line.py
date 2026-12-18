"""ci_gate.sh 结论行必须如实反映 pyright 状态（D6 收尾，2026-10-22）。

背景：check_static_diagnostics.py 在分析器墙钟超限时以 advisory 放行（exit 0），
本轮没有类型诊断数据，只落机器可读态 status=unknown。放行语义保留（环境性超时
不该把开发侧 push 门禁变成永久红），但 wrapper 的收尾行不得再声称「pyright 已
通过」。本用例在临时根目录用桩 python/npm 跑**真实** scripts/ci_gate.sh，锁定两条
分支的呈现差异：unknown ⇒ 不得出现「✅ 全链路通过」；complete ⇒ 保持原文案。
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_SCRIPT = REPO_ROOT / "scripts" / "ci_gate.sh"

_FAKE_PYTHON = """#!/bin/sh
case "$*" in
  *"-c"*) echo /tmp; exit 0 ;;
  *"--tool pyright"*) printf '%s\\n' "$FAKE_PYRIGHT_OUTPUT"; exit 0 ;;
  *"pytest"*)
    if [ -n "${CAPTURE_HOME_FILE:-}" ]; then printf '%s' "$HOME" > "$CAPTURE_HOME_FILE"; fi
    if [ -n "${CAPTURE_TMP_FILE:-}" ]; then printf 'python:%s\\n' "${TMPDIR:-}" >> "$CAPTURE_TMP_FILE"; fi ;;
esac
exit 0
"""

_FAKE_NPM = """#!/bin/sh
if [ -n "${CAPTURE_TMP_FILE:-}" ]; then printf 'npm:%s\\n' "${TMPDIR:-}" >> "$CAPTURE_TMP_FILE"; fi
mkdir -p dist && : > dist/index.html
"""

# 抖动通道桩（2026-11-11 P1-1）：第一次并行全量返回红，serial 单点与并行复跑均绿。
# 桩用 $0 同目录的计数文件判次，不依赖外部状态目录。
_FAKE_PYTHON_FLAKY = """#!/bin/sh
_STATE="$(dirname "$0")/.fake-state"
mkdir -p "$_STATE"
case "$*" in
  *"--tool pyright"*) printf '%s\\n' "$FAKE_PYRIGHT_OUTPUT"; exit 0 ;;
  *"-m pytest"*)
    case "$*" in
      *"--dist worksteal"*)
        _N=$(cat "$_STATE/parallel_calls" 2>/dev/null || echo 0)
        _N=$((_N + 1))
        echo "$_N" > "$_STATE/parallel_calls"
        if [ "$_N" -eq 1 ]; then
          echo "=========================== short test summary info ============================"
          echo "FAILED tests/unit/test_flaky_sample.py::test_under_load - assert 1 == 2"
          echo "1 failed, 42 passed in 9.9s"
          exit 1
        fi
        exit 0
        ;;
    esac
    exit 0
    ;;
  *"-c"*) echo "$HOME"; exit 0 ;;
esac
exit 0
"""

# 混合 FAILED/ERROR 桩：首轮并行同时给出断言失败与 setup 错误。两类都必须进入
# fail_files——写成两个 grep 会共用同一 stdin，前一个读到 EOF 后后一个恒空
# （准入审查 P1，subagent_1074ccd0465f），ERROR 摘要行会被静默丢弃。
_FAKE_PYTHON_MIXED = """#!/bin/sh
_STATE="$(dirname "$0")/.fake-state"
mkdir -p "$_STATE"
case "$*" in
  *"--tool pyright"*) echo "$FAKE_PYRIGHT_OUTPUT"; exit 0 ;;
  *"-m pytest"*)
    case "$*" in
      *"--dist worksteal"*)
        _N=$(cat "$_STATE/parallel_calls" 2>/dev/null || echo 0)
        _N=$((_N + 1))
        echo "$_N" > "$_STATE/parallel_calls"
        if [ "$_N" -eq 1 ]; then
          echo "=========================== short test summary info ============================"
          echo "FAILED tests/unit/test_flaky_sample.py::test_under_load - assert 1 == 2"
          echo "ERROR tests/unit/test_error_sample.py::test_setup - fixture error"
          echo "1 failed, 1 error, 42 passed in 9.9s"
          exit 1
        fi
        exit 0
        ;;
    esac
    exit 0
    ;;
  *"-c"*) echo "$HOME"; exit 0 ;;
esac
exit 0
"""

# 产品日志反例桩：同一份首轮红输出里混入两行以 "ERROR " 开头的产品日志——一行在
# short summary 段之前（应被摘要段切片排除），一行在摘要段之后（路径不存在，应被
# 真实路径校验排除）。两者都不得被当成测试标识，否则 pytest 收到不存在的路径 →
# no tests ran → usage error(4)，真实失败被伪装成门禁脚本错误（D-B2-09 串行复核空转）。
_FAKE_PYTHON_PRODUCT_LOG = """#!/bin/sh
_STATE="$(dirname "$0")/.fake-state"
mkdir -p "$_STATE"
case "$*" in
  *"--tool pyright"*) echo "$FAKE_PYRIGHT_OUTPUT"; exit 0 ;;
  *"-m pytest"*)
    case "$*" in
      *"--dist worksteal"*)
        _N=$(cat "$_STATE/parallel_calls" 2>/dev/null || echo 0)
        _N=$((_N + 1))
        echo "$_N" > "$_STATE/parallel_calls"
        if [ "$_N" -eq 1 ]; then
          echo "ERROR llm_loop.runtime.manifest 摘要段之前的产品日志"
          echo "=========================== short test summary info ============================"
          echo "FAILED tests/unit/test_flaky_sample.py::test_under_load - assert 1 == 2"
          echo "ERROR llm_loop.runtime.manifest 摘要段之后的产品日志"
          echo "1 failed, 42 passed in 9.9s"
          exit 1
        fi
        exit 0
        ;;
    esac
    exit 0
    ;;
  *"-c"*) echo "$HOME"; exit 0 ;;
esac
exit 0
"""


def _read_flaky_manifest(stdout: str) -> str:
    marker = "首轮红清单落盘："
    manifest_line = next(ln for ln in stdout.splitlines() if marker in ln)
    manifest = Path(manifest_line.split(marker, 1)[1].strip())
    assert manifest.is_file(), manifest_line
    return manifest.read_text(encoding="utf-8")


def test_mixed_failed_and_error_summary_lines_are_both_collected(tmp_path: Path) -> None:
    """FAILED 与 ERROR 摘要行必须同时进入 fail_files（单次 grep 的回归防线）。"""
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=_FAKE_PYTHON_MIXED)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "FLAKY-PASS" in result.stdout
    assert "并行首轮 2 文件红" in result.stdout
    body = _read_flaky_manifest(result.stdout)
    assert "tests/unit/test_flaky_sample.py" in body
    assert "tests/unit/test_error_sample.py" in body


def test_product_log_error_lines_are_not_collected_as_test_ids(tmp_path: Path) -> None:
    """产品日志的 ERROR 行不得被当成测试标识（摘要段切片 + 真实路径双防线）。"""
    result = _run_gate(
        tmp_path, "R9 pyright status=complete", python_script=_FAKE_PYTHON_PRODUCT_LOG
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "FLAKY-PASS" in result.stdout
    assert "并行首轮 1 文件红" in result.stdout
    body = _read_flaky_manifest(result.stdout)
    assert body.strip() == "tests/unit/test_flaky_sample.py"
    assert "llm_loop.runtime.manifest" not in body


def _make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _run_gate(
    tmp_path: Path,
    pyright_output: str,
    *,
    python_script: str = _FAKE_PYTHON,
    symlink_cwd: bool = False,
    capture_home_file: Path | None = None,
    capture_tmp_file: Path | None = None,
    mode: str | None = None,
) -> subprocess.CompletedProcess[str]:
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(GATE_SCRIPT, root / "scripts" / "ci_gate.sh")

    # 门禁只认 pytest short summary 段、且要求提取出的路径真实存在（c32496704）：
    # 模拟工作树必须提供被引用到的测试文件，否则 fail_files 恒空 → 直接走
    # "No failed test identifiers" fail-closed 分支，抖动/红数对账路径根本到不了。
    for sample in ("test_flaky_sample.py", "test_error_sample.py"):
        sample_path = root / "tests" / "unit" / sample
        sample_path.parent.mkdir(parents=True, exist_ok=True)
        sample_path.write_text(
            "# simulated test file for ci_gate fail_files extraction\n", encoding="utf-8"
        )

    fake_python = root / ".venv" / "bin" / "python"
    fake_python.parent.mkdir(parents=True)
    fake_python.write_text(python_script, encoding="utf-8")
    _make_executable(fake_python)

    fake_pytest = fake_python.with_name("pytest")
    fake_pytest.write_text("#!/bin/sh\necho 'chosen venv pytest'\n", encoding="utf-8")
    _make_executable(fake_pytest)

    (root / "webui" / "node_modules").mkdir(parents=True)
    fake_npm = root / "stub-bin" / "npm"
    fake_npm.parent.mkdir(parents=True)
    fake_npm.write_text(_FAKE_NPM, encoding="utf-8")
    _make_executable(fake_npm)

    env = dict(os.environ)
    env["PY"] = str(fake_python)
    env["FAKE_PYRIGHT_OUTPUT"] = pyright_output
    env["PATH"] = f"{fake_npm.parent}{os.pathsep}{env.get('PATH', '')}"
    if capture_home_file is not None:
        env["CAPTURE_HOME_FILE"] = str(capture_home_file)
    if capture_tmp_file is not None:
        env["CAPTURE_TMP_FILE"] = str(capture_tmp_file)
    run_root = root
    if symlink_cwd:
        run_root = tmp_path / "root-link"
        run_root.symlink_to(root, target_is_directory=True)
        env["PWD"] = str(run_root)
    return subprocess.run(
        ["bash", "scripts/ci_gate.sh"] + ([mode] if mode else []),
        cwd=run_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_unknown_pyright_does_not_claim_full_pass(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, "R9 pyright status=unknown reason=wallclock_advisory timeout_s=600")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "pyright=UNKNOWN" in result.stdout
    assert "✅ ci_gate 全链路通过" not in result.stdout


def test_complete_pyright_keeps_full_pass_line(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, "R9 pyright status=complete")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "✅ ci_gate 全链路通过" in result.stdout
    assert "pyright=UNKNOWN" not in result.stdout


def test_missing_test_dependency_stops_before_long_analysis(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, "", python_script="#!/bin/sh\nexit 1\n")
    assert result.returncode != 0
    assert "CI test dependencies unavailable" in result.stderr
    assert "Ruff 全树" not in result.stdout


def test_gate_exposes_selected_venv_tools_to_child_commands(tmp_path: Path) -> None:
    python_script = _FAKE_PYTHON.replace("esac\nexit 0", """esac
case "$*" in
  *"-m pytest"*)
    [ "$(command -v pytest)" = "$(dirname "$0")/pytest" ] || exit 37
    pytest --version ;;
esac
exit 0""")
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=python_script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "chosen venv pytest" in result.stdout


def test_ci_home_is_physical_when_checkout_uses_symlink(tmp_path: Path) -> None:
    captured_home = tmp_path / "captured-home.txt"
    result = _run_gate(
        tmp_path,
        "R9 pyright status=complete",
        symlink_cwd=True,
        capture_home_file=captured_home,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert captured_home.read_text(encoding="utf-8") == str(
        (tmp_path / "root" / "data" / ".ci-test-home").resolve()
    )


def test_flaky_xdist_pass_is_not_reported_as_clean_pass(tmp_path: Path) -> None:
    """抖动放行必须与零失败绿在输出上可区分（P1-1，2026-11-11）。

    RULE-AI-35 的「应拦输入」在此表现为「应可区分输入」：修复前真实 ci_gate.sh 在
    抖动路径上打印一行 ⚠️ 后继续走无条件 ✅，抖动绿与干净绿对外不可分辨，下游引用
    「CI 绿」作发布/合并资格时会把一次真实首轮红当成零失败证据。
    """
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=_FAKE_PYTHON_FLAKY)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "分布抖动" in result.stdout
    assert "FLAKY-PASS" in result.stdout
    assert "✅ ci_gate 全链路通过" not in result.stdout
    assert "test_flaky_sample.py" in result.stdout
    assert "并行首轮 1 文件红" in result.stdout  # $n_files 真被取到，不是空串
    # 「落盘」必须可核验，不能只验回显：取回清单路径并核对内容。
    marker = "首轮红清单落盘："
    manifest_line = next(ln for ln in result.stdout.splitlines() if marker in ln)
    manifest = Path(manifest_line.split(marker, 1)[1].strip())
    assert manifest.is_file(), manifest_line
    assert "test_flaky_sample.py" in manifest.read_text(encoding="utf-8")


def test_clean_run_never_claims_flaky(tmp_path: Path) -> None:
    result = _run_gate(tmp_path, "R9 pyright status=complete")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "FLAKY-PASS" not in result.stdout
    assert "✅ ci_gate 全链路通过" in result.stdout


def test_node_tmp_is_private_without_rebinding_python_tmp(tmp_path: Path, monkeypatch) -> None:
    caller_tmp = tmp_path / "system-temp"
    caller_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(caller_tmp))
    capture = tmp_path / "temp-environments.txt"
    result = _run_gate(tmp_path, "R9 pyright status=complete", capture_tmp_file=capture)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = [line.split(":", 1) for line in capture.read_text().splitlines()]
    python_tmp = [value for process, value in observed if process == "python"]
    node_tmp = [value for process, value in observed if process == "npm"]
    assert python_tmp and set(python_tmp) == {str(caller_tmp)}
    assert len(node_tmp) == 2
    expected = tmp_path / "root" / "data" / ".ci-test-home" / "tmp"
    assert {Path(value).resolve() for value in node_tmp} == {expected.resolve()}
    assert not caller_tmp.is_relative_to(tmp_path / "root")


def test_gate_clears_inherited_git_common_dir(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source"
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    monkeypatch.setenv("GIT_COMMON_DIR", str(source / ".git"))
    monkeypatch.setenv("GIT_DIR", str(source / ".git"))
    python_script = """#!/bin/sh
if [ -n "${GIT_COMMON_DIR:-}${GIT_DIR:-}" ]; then exit 99; fi
case "$*" in
  *"--tool pyright"*) echo 'R9 pyright status=complete' ;;
  *"-c"*) git init -q --bare "$PWD/fixture-remote" ;;
esac
exit 0
"""
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=python_script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert subprocess.check_output(
        ["git", "config", "--file", str(source / ".git" / "config"), "--get", "core.bare"],
        text=True,
    ).strip() == "false"


def test_bare_config_is_classified_without_automatic_repair(tmp_path: Path) -> None:
    root = tmp_path / "bare"
    subprocess.run(["git", "init", "-q", "--bare", str(root)], check=True)
    scripts = root / "scripts"
    scripts.mkdir()
    config = root / "config"
    before = config.read_bytes()
    for name in ("ci_gate.sh", "r9_commit.sh"):
        shutil.copy2(REPO_ROOT / "scripts" / name, scripts / name)
        result = subprocess.run(
            ["bash", str(scripts / name)], cwd=root, capture_output=True,
            text=True, timeout=10, check=False,
        )
        assert result.returncode == 78, result.stdout + result.stderr
        assert "GIT_WORKSPACE_ENVIRONMENT_ERROR" in result.stderr
        assert config.read_bytes() == before


@pytest.mark.parametrize("variable", ["GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"])
def test_gate_clears_inherited_git_config_override(tmp_path: Path, monkeypatch, variable: str) -> None:
    foreign = tmp_path / "foreign"
    subprocess.run(["git", "init", "-q", str(foreign)], check=True)
    override = tmp_path / "foreign.gitconfig"
    for key, value in (("core.worktree", foreign), ("core.hooksPath", foreign / "hooks")):
        subprocess.run(["git", "config", "--file", str(override), key, str(value)], check=True)
    before = (foreign / ".git" / "config").read_bytes()
    monkeypatch.setenv(variable, str(override))
    python_script = """#!/bin/sh
if [ -n "${GIT_CONFIG_GLOBAL:-}${GIT_CONFIG_SYSTEM:-}" ]; then exit 99; fi
case "$*" in
  *"--tool pyright"*) echo 'R9 pyright status=complete' ;;
  *"-c"*) git init -q --bare "$PWD/fixture-remote" ;;
esac
exit 0
"""
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=python_script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (foreign / ".git" / "config").read_bytes() == before

def test_full_does_not_repeat_quick_or_guard_report(tmp_path: Path) -> None:
    fake = _FAKE_PYTHON.replace('*"pytest"*)', '*"pytest"*)\n    echo "TEST_ARGS: $*"')
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=fake)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = [line for line in result.stdout.splitlines() if line.startswith("TEST_ARGS:")]
    assert len(calls) == 4, calls
    assert not any("tier0" in line or "-m guard_report" in line for line in calls)
    assert any("--dist worksteal" in line for line in calls)
    assert any("serial_signal" in line and "--dist" not in line for line in calls)
    assert any("serial_perf" in line and "--dist" not in line for line in calls)


def test_quick_keeps_tier0_and_never_claims_full(tmp_path: Path) -> None:
    fake = _FAKE_PYTHON.replace('*"pytest"*)', '*"pytest"*)\n    echo "TEST_ARGS: $*"')
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=fake, mode="--quick")
    assert result.returncode == 0, result.stdout + result.stderr
    calls = [line for line in result.stdout.splitlines() if line.startswith("TEST_ARGS:")]
    assert calls == ["TEST_ARGS: -m pytest -m tier0 and not real_llm -q"]
    assert "ci_gate 全链路通过" not in result.stdout


def test_incomplete_parallel_execution_does_not_retry(tmp_path: Path) -> None:
    fake = _FAKE_PYTHON_FLAKY.replace("exit 1", "exit 2")
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=fake)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "execution incomplete" in result.stderr
    assert "serial 单点复核" not in result.stdout


def test_release_stops_on_first_parallel_failure(tmp_path: Path) -> None:
    result = _run_gate(
        tmp_path, "R9 pyright status=complete",
        python_script=_FAKE_PYTHON_FLAKY, mode="--release",
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "first-round failure retained" in result.stderr
    assert "serial 单点复核" not in result.stdout


@pytest.mark.parametrize("first_report_ok", [True, False])
def test_registered_red_requires_both_reports(tmp_path: Path, first_report_ok: bool) -> None:
    fake = _FAKE_PYTHON_FLAKY.replace(
        '  *"-m pytest"*)', """  *"red_reconciliation.py"*)
    echo "RECONCILE: $*"
    case "$*" in
      *"/report.xml"*) exit FIRST_RC ;;
    esac
    exit 0 ;;
  *"-m pytest"*)""",
    ).replace("FIRST_RC", "0" if first_report_ok else "1")
    fake = fake.replace(
        '        exit 0\n        ;;',
        '        exit 0\n        ;;\n      *"test_flaky_sample.py"*) exit 1 ;;',
    )
    result = _run_gate(tmp_path, "R9 pyright status=complete", python_script=fake)
    out = result.stdout + result.stderr
    assert "RECONCILE:" in out and "/report.xml --require-red" in out
    assert "ci_gate 全链路通过" not in out
    if first_report_ok:
        assert result.returncode == 0, out
        assert "/serial.log.xml --require-red" in out
        assert "KNOWN-RED" in out
    else:
        assert result.returncode != 0, out
        assert "KNOWN-RED" not in out

def test_gate_drops_checkout_local_python_temp(tmp_path: Path, monkeypatch) -> None:
    contaminated = tmp_path / "root" / "webui" / ".tmp-tmp"
    contaminated.mkdir(parents=True)
    for variable in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(variable, str(contaminated))
    capture = tmp_path / "temp-environments.txt"
    result = _run_gate(tmp_path, "R9 pyright status=complete", capture_tmp_file=capture)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = capture.read_text().splitlines()
    assert "python:" in observed
    assert all(str(contaminated) not in line for line in observed)
    assert "[R9_ENV] ignored checkout-local TMPDIR" in result.stdout
    assert contaminated.is_dir()
